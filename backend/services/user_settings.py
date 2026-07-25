"""Per-user application settings — the user's own LLM API key, provider, and model.

The app is bring-your-own-key: each signed-in user stores their own API
key so no secret ever lives in the repo / .env. Keys are encrypted at rest with
the server's Fernet key (see crypto.py) before being stored.

Supported providers (all OpenAI-compatible REST):
  openai  — standard api.openai.com
  groq    — api.groq.com/openai/v1  (very generous free tier)
  gemini  — Google Generative Language OpenAI-compat endpoint

Storage, in priority order:
  1. Supabase table `qa_settings` (one row per user, keyed by user_id)
  2. Local encrypted file (outputs/.user_settings.json) — graceful fallback
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional, Tuple

from backend.services import crypto
from backend.services import supabase_auth as sb

_FILE = os.environ.get(
    "QA_USER_SETTINGS_PATH",
    os.path.join(os.environ.get("QA_OUTPUT_DIR", "outputs"), ".user_settings.json"),
)

# ----------------------------------------------------------------- provider config
PROVIDER_BASE_URLS: Dict[str, str] = {
    "openai": "",
    "groq": "https://api.groq.com/openai/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
}

PROVIDER_MODELS: Dict[str, list] = {
    "openai": [
        ("gpt-4o-mini", "GPT-4o Mini (fast, cheap)"),
        ("gpt-4o", "GPT-4o"),
        ("gpt-4-turbo", "GPT-4 Turbo"),
        ("gpt-3.5-turbo", "GPT-3.5 Turbo"),
    ],
    "groq": [
        ("llama-3.3-70b-versatile", "Llama 3.3 70B (recommended)"),
        ("llama-3.1-70b-versatile", "Llama 3.1 70B"),
        ("mixtral-8x7b-32768", "Mixtral 8x7B"),
        ("gemma2-9b-it", "Gemma 2 9B"),
    ],
    "gemini": [
        ("gemini-2.0-flash", "Gemini 2.0 Flash (recommended)"),
        ("gemini-1.5-flash", "Gemini 1.5 Flash"),
        ("gemini-1.5-pro", "Gemini 1.5 Pro"),
    ],
}

SUPPORTED_PROVIDERS = list(PROVIDER_BASE_URLS.keys())


# --------------------------------------------------------------- local file
def _load_file() -> Dict[str, Any]:
    try:
        if os.path.exists(_FILE):
            with open(_FILE, "r", encoding="utf-8") as fh:
                return json.load(fh) or {}
    except Exception:  # noqa: BLE001
        pass
    return {}


def _save_file(data: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(_FILE) or ".", exist_ok=True)
        with open(_FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        try:
            os.chmod(_FILE, 0o600)
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        print(f"[settings] could not persist local settings: {exc}")


def _enc(value: str) -> str:
    return crypto.encrypt(value) if (value and crypto.available()) else value


def _dec(value: str) -> str:
    if not value:
        return ""
    return crypto.decrypt(value) if crypto.available() else value


# --------------------------------------------------------------- public API
def get_openai_key(user_token: Optional[str], uid: Optional[str]) -> Optional[str]:
    """Return the user's decrypted OpenAI key, or None if they haven't set one."""

    # Prefer Supabase (synced) when available.
    if user_token and uid and sb.configured():
        try:
            row = sb.get_user_settings(user_token, uid)
            if row and row.get("openai_key_enc"):
                key = _dec(row["openai_key_enc"])
                if key:
                    return key
        except Exception as exc:  # noqa: BLE001 - table missing / transport: fall back
            print(f"[settings] supabase read failed, using local store: {exc}")
    # Local fallback.
    if uid:
        enc = _load_file().get(uid, {}).get("openai_key_enc")
        if enc:
            return _dec(enc) or None
    return None


def get_openai_base_url(user_token: Optional[str], uid: Optional[str]) -> Optional[str]:
    """Return the user's custom OpenAI-compatible base URL, or None."""

    if user_token and uid and sb.configured():
        try:
            row = sb.get_user_settings(user_token, uid)
            if row and row.get("openai_base_url_enc"):
                url = _dec(row["openai_base_url_enc"])
                if url:
                    return url
        except Exception as exc:  # noqa: BLE001
            print(f"[settings] supabase read failed, using local store: {exc}")
    if uid:
        enc = _load_file().get(uid, {}).get("openai_base_url_enc")
        if enc:
            return _dec(enc) or None
    return None


def set_openai_key(
    user_token: Optional[str],
    uid: Optional[str],
    key: str,
    base_url: str = "",
    provider: str = "openai",
    model: str = "",
) -> bool:
    """Encrypt and store the user's API key, provider, and model."""

    key = (key or "").strip()
    base_url = (base_url or "").strip().rstrip("/")
    provider = (provider or "openai").strip().lower()
    model = (model or "").strip()
    if not uid or not key:
        return False
    enc = _enc(key)
    url_enc = _enc(base_url) if base_url else ""
    payload = {
        "user_id": uid,
        "openai_key_enc": enc,
        "openai_base_url_enc": url_enc,
        "llm_provider": provider,
        "llm_model": model,
    }
    if user_token and sb.configured():
        try:
            if sb.upsert_user_settings(user_token, payload):
                return True
        except Exception as exc:  # noqa: BLE001 - fall back to local
            print(f"[settings] supabase write failed, using local store: {exc}")
    data = _load_file()
    row = data.setdefault(uid, {})
    row["openai_key_enc"] = enc
    row["openai_base_url_enc"] = url_enc
    row["llm_provider"] = provider
    row["llm_model"] = model
    _save_file(data)
    return True


def clear_openai_key(user_token: Optional[str], uid: Optional[str]) -> bool:
    if not uid:
        return False
    if user_token and sb.configured():
        try:
            sb.upsert_user_settings(
                user_token,
                {
                    "user_id": uid,
                    "openai_key_enc": "",
                    "openai_base_url_enc": "",
                    "llm_provider": "openai",
                    "llm_model": "",
                },
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[settings] supabase clear failed: {exc}")
    data = _load_file()
    if uid in data:
        for k in ("openai_key_enc", "openai_base_url_enc", "llm_provider", "llm_model"):
            data[uid].pop(k, None)
        _save_file(data)
    return True


def has_openai_key(user_token: Optional[str], uid: Optional[str]) -> bool:
    return bool(get_openai_key(user_token, uid))


def get_llm_provider(user_token: Optional[str], uid: Optional[str]) -> str:
    """Return the user's saved LLM provider slug (default: openai)."""
    if user_token and uid and sb.configured():
        try:
            row = sb.get_user_settings(user_token, uid)
            if row and row.get("llm_provider"):
                return row["llm_provider"]
        except Exception:  # noqa: BLE001
            pass
    if uid:
        return _load_file().get(uid, {}).get("llm_provider", "openai")
    return "openai"


def get_llm_model(user_token: Optional[str], uid: Optional[str]) -> str:
    """Return the user's saved model ID (empty = use server env default)."""
    if user_token and uid and sb.configured():
        try:
            row = sb.get_user_settings(user_token, uid)
            if row and row.get("llm_model"):
                return row["llm_model"]
        except Exception:  # noqa: BLE001
            pass
    if uid:
        return _load_file().get(uid, {}).get("llm_model", "")
    return ""


def resolve_run_key(
    user_token: Optional[str], uid: Optional[str]
) -> Tuple[Optional[str], Optional[str], str, str, str]:
    """Return (key, base_url, source, provider, model) for a run.

    base_url is auto-derived from the provider when not explicitly saved.
    source is 'user' or 'none'.
    """
    user_key = get_openai_key(user_token, uid)
    if user_key:
        provider = get_llm_provider(user_token, uid)
        model = get_llm_model(user_token, uid)
        saved_url = get_openai_base_url(user_token, uid)
        base_url = saved_url or PROVIDER_BASE_URLS.get(provider, "")
        return user_key, base_url or None, "user", provider, model
    return None, None, "none", "openai", ""


def masked(key: str) -> str:
    """A safe display form of a key: sk-…last4."""
    if not key:
        return ""
    tail = key[-4:] if len(key) >= 4 else key
    return f"{key[:3]}…{tail}" if len(key) > 7 else "…" + tail
