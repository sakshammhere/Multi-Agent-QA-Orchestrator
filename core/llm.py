"""The single LLM 'brain' shared by every reasoning agent.

Design goals (reliability over cleverness):
- One entry point: `LLM.complete(system, user, context)` -> dict.
- Real OpenAI only (temperature 0, JSON mode). No offline mock.
- A fallback CHAIN of models: the primary model is tried first, then each
  fallback in order. A call "fails" if it raises OR returns unparseable JSON.
- If no API key is configured, or every model in the chain fails, we raise a
  clear `LLMError` so the run fails loudly instead of producing fake results.
- All successful outputs are parsed JSON dicts, so downstream agents can rely on
  their shapes.

Configuration:
    api_key                   required — supplied by the authenticated user
    base_url                  optional — their OpenAI-compatible endpoint/gateway
    OPENAI_MODEL              server-side primary model selection (default: gpt-5.5)
    OPENAI_FALLBACK_MODELS    optional comma-separated fallbacks (default: none)
    OPENAI_TEMPERATURE        optional float (default: 0)
"""

from __future__ import annotations

import json
import os
import re
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple


class LLMError(RuntimeError):
    """Raised when the LLM is unconfigured or every model in the chain fails."""


def _split_models(raw: str) -> List[str]:
    return [m.strip() for m in (raw or "").replace("\n", ",").split(",") if m.strip()]


def _temperature_unsupported(exc: Exception) -> bool:
    """True if the error is specifically 'this model rejects the temperature value'."""

    text = str(exc).lower()
    return "temperature" in text and (
        "does not support" in text
        or "unsupported_value" in text
        or "unsupported value" in text
        or "only the default" in text
        or "only default" in text
    )


def _diagnose(exc: Exception) -> Tuple[bool, str]:
    """Classify an OpenAI call failure.

    Returns (fatal, message). "fatal" means the SAME failure will hit every
    model/attempt (quota exhausted, bad/expired key, no access), so we should
    stop immediately with a clear message instead of hanging on retries and
    fallbacks. Non-fatal errors (transient rate limits, connection blips,
    unparseable output) let the caller try the next model.
    """

    name = type(exc).__name__
    text = str(exc).lower()

    # Billing / quota exhausted — retrying never helps.
    if (
        "insufficient_quota" in text
        or "exceeded your current quota" in text
        or "billing" in text
        or "not enough credits" in text
        or "no active subscription" in text
    ):
        return True, (
            "Your API quota is used up — the account has no remaining "
            "credits/billing. Add credits in your provider dashboard, or switch "
            "to a different key in Settings, then run again."
        )

    # Model not available / not allowed on this key or endpoint. Some gateways
    # return 403 (PermissionDenied) for a *disallowed model* — check the text
    # BEFORE the generic auth/permission check below so we don't mislabel it as
    # an expired key.
    if (
        name == "NotFoundError"
        or "does not exist" in text
        or "model_not_found" in text
        or "not allowed" in text
        or "not listed" in text
        or "model not found" in text
        or (
            "model" in text and "not" in text and ("allow" in text or "support" in text)
        )
    ):
        return True, (
            "The requested model isn't available on your API key/endpoint. "
            "Check that you've selected a supported model in Settings, then run again."
        )

    # Bad or expired key / token.
    if (
        name in ("AuthenticationError", "PermissionDeniedError")
        or "invalid api key" in text
        or "incorrect api key" in text
        or "invalid_api_key" in text
        or "401" in text
        or ("expired" in text)
        or "token is not active" in text
        or "unauthorized" in text
    ):
        return True, (
            "Your API key was rejected — it's invalid or expired. Update "
            "it in Settings, then run again."
        )

    # Transient — let the fallback chain try again.
    return False, f"{name}: {exc}"


class LLM:
    def __init__(
        self,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        provider: str = "openai",
        usage_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> None:
        # Keys and custom endpoints are always supplied for the authenticated
        # user. Never fall back to a server environment secret.
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "").strip() or None
        self.provider = (provider or "openai").strip().lower()

        try:
            self.temperature = (
                temperature
                if temperature is not None
                else float(os.environ.get("OPENAI_TEMPERATURE", "0"))
            )
        except ValueError:
            self.temperature = 0.0

        # Per-request timeout (seconds). Reasoning models (e.g. gpt-5.x) can be
        # slow on large code-review / test-generation batches, so this defaults
        # high and is configurable. Fatal errors (bad key/quota) are still
        # classified and raised immediately, so a long timeout only affects
        # genuinely slow generations, never dead keys.
        try:
            self.timeout = float(os.environ.get("OPENAI_TIMEOUT", "180"))
        except ValueError:
            self.timeout = 180.0
        try:
            self.max_retries = int(os.environ.get("OPENAI_MAX_RETRIES", "2"))
        except ValueError:
            self.max_retries = 2

        # Build the model chain: primary first, then unique fallbacks.
        primary = (model or os.environ.get("OPENAI_MODEL", "gpt-5.5")).strip()
        fallbacks = _split_models(os.environ.get("OPENAI_FALLBACK_MODELS", ""))
        chain: List[str] = []
        for m in [primary, *fallbacks]:
            if m and m not in chain:
                chain.append(m)
        self.models = chain
        self.model = chain[0] if chain else ""

        # `mode` is surfaced in the report/history ("llm_mode"). Keep it truthful.
        self.mode = (
            f"{self.provider}:{self.model}"
            if self.api_key and self.model
            else "unconfigured"
        )
        self._client = None  # lazily created
        self._usage_callback = usage_callback
        # The single OpenAI client is shared across agents and is safe to call
        # from multiple threads; these locks guard one-time client creation and
        # the (possibly non-thread-safe) usage callback so agents can fan out
        # LLM calls concurrently.
        self._client_lock = threading.Lock()
        self._usage_lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self.api_key and self.models)

    # ------------------------------------------------------------------ public
    def complete(
        self,
        system: str,
        user: str,
        context: Optional[Dict[str, Any]] = None,
        stage: str = "Uncategorized",
    ) -> Dict[str, Any]:
        """Return a parsed JSON dict from the first model that succeeds.

        Tries each model in the chain in order. Raises `LLMError` if the brain is
        unconfigured or every model fails (never returns fabricated data).
        """

        if not self.configured:
            raise LLMError(
                "No API key is set for your account. Add your key in "
                "Settings to run tests."
            )

        errors: List[str] = []
        for i, model in enumerate(self.models):
            try:
                result, usage = self._complete_openai(system, user, model)
            except Exception as exc:  # noqa: BLE001 - try the next model
                fatal, message = _diagnose(exc)
                if fatal:
                    # Same key/account => every model & attempt will fail the
                    # same way. Stop now with a clear, actionable message.
                    print(f"[brain] fatal LLM error on '{model}': {exc}")
                    raise LLMError(message) from exc
                errors.append(f"{model}: {type(exc).__name__}: {exc}")
                self._log_fallback(i, model, str(exc))
                continue
            self._record_usage(stage, model, usage)
            if result.get("_parse_error"):
                errors.append(f"{model}: unparseable JSON response")
                self._log_fallback(i, model, "unparseable JSON")
                continue
            return result

        raise LLMError(
            "All configured models failed (" + " | ".join(self.models) + "). "
            "Last errors: " + " ; ".join(errors[-3:])
        )

    def _log_fallback(self, index: int, model: str, reason: str) -> None:
        nxt = self.models[index + 1] if index + 1 < len(self.models) else None
        if nxt:
            print(f"[brain] model '{model}' failed ({reason}); falling back to '{nxt}'")
        else:
            print(f"[brain] model '{model}' failed ({reason}); no more fallbacks")

    # ------------------------------------------------------------------ openai
    def _complete_openai(
        self, system: str, user: str, model: str
    ) -> Tuple[Dict[str, Any], Dict[str, int]]:
        if self._client is None:
            with self._client_lock:
                if self._client is None:
                    from openai import OpenAI  # lazy import; optional dependency

                    # Cap retries/timeout so a dead key or exhausted quota fails
                    # fast (the SDK otherwise retries 429s with long exponential
                    # backoff, which is what made runs appear to hang). The
                    # timeout is generous for slow reasoning models but
                    # configurable via OPENAI_TIMEOUT.
                    kwargs: Dict[str, Any] = {
                        "api_key": self.api_key,
                        "max_retries": self.max_retries,
                        "timeout": self.timeout,
                    }
                    if self.base_url:
                        kwargs["base_url"] = self.base_url
                    self._client = OpenAI(**kwargs)

        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

        def _create(with_temperature: bool):
            params: Dict[str, Any] = {
                "model": model,
                "response_format": {"type": "json_object"},
                "messages": messages,
            }
            if with_temperature:
                params["temperature"] = self.temperature
            return self._client.chat.completions.create(**params)

        try:
            resp = _create(with_temperature=True)
        except Exception as exc:  # noqa: BLE001
            # Some newer/reasoning models (e.g. gpt-5.x) only accept the default
            # temperature. Detect that specific rejection and retry using the
            # model's default rather than failing the whole run.
            if self.temperature != 1 and _temperature_unsupported(exc):
                print(
                    f"[brain] '{model}' rejects temperature={self.temperature}; retrying with model default"
                )
                resp = _create(with_temperature=False)
            else:
                raise

        usage = getattr(resp, "usage", None)
        usage_data = {
            "input_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
            "output_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
            "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
        }
        return self._safe_json(resp.choices[0].message.content or ""), usage_data

    def _record_usage(self, stage: str, model: str, usage: Dict[str, int]) -> None:
        if not self._usage_callback:
            return
        try:
            with self._usage_lock:
                self._usage_callback({"stage": stage, "model": model, **usage})
        except Exception as exc:  # noqa: BLE001 - telemetry must never fail a QA run
            print(f"[brain] token usage callback failed: {exc}")

    # -------------------------------------------------------------- json guard
    @staticmethod
    def _safe_json(raw: str) -> Dict[str, Any]:
        """Best-effort JSON extraction from a model response."""

        try:
            return json.loads(raw)
        except Exception:  # noqa: BLE001
            pass
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:  # noqa: BLE001
                pass
        return {"_parse_error": True, "raw": raw}
