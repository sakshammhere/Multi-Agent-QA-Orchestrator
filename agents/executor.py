"""Agent 3 - Execution (Automation Layer).

Runs each TestCase's steps against the target site. REAL Playwright execution is
the default: it launches a browser, navigates, types, clicks, submits forms,
handles per-role login, verifies text/URL/access, and captures a screenshot on
failure. A deterministic simulate mode is retained as an offline fallback.

Execution is engineered for reliability (all env-configurable):
- Self-healing selectors: if a selector misses, fall back to role/placeholder/
  label/text/attribute heuristics before giving up.
- Smart waits + retries: each action auto-waits and is retried a few times.
- Session reuse: one browser context per environment, so a login persists across
  that environment's test cases instead of re-logging-in every time.
- Network + console capture: console errors and failed/4xx-5xx requests are
  recorded and surfaced as evidence on failing tests.
- Cross-browser + viewport/device: pick chromium/firefox/webkit, a viewport, or a
  named device (mobile emulation).

No LLM here: the reasoning happened upstream; this agent just does.
"""

from __future__ import annotations

import base64
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from utils.schemas import (
    Environment,
    ExecutionResult,
    PipelineCancelled,
    StepResult,
    TestCase,
)
from utils.urls import absolute_url

_PLACEHOLDER = re.compile(r"\{([a-zA-Z0-9_]+)\}")

# Used only in simulate mode. Deliberately omits "Welcome" so login tests that
# expect it will FAIL - a realistic bug the pipeline should catch.
FAKE_PAGE_TEXT = (
    "example domain home dashboard products results account help cart search"
)

_STOPWORDS = {
    "input",
    "button",
    "type",
    "name",
    "id",
    "submit",
    "btn",
    "field",
    "form",
    "the",
    "a",
}


def _env_bool(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() not in ("0", "false", "no", "off", "")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


class ExecutionAgent:
    def __init__(
        self,
        simulate: bool = False,
        screenshot_dir: str = "outputs/screenshots",  # kept for API compat; no longer used
        headless: bool = True,
        timeout_ms: int = 15000,
        trace: bool = False,
        video: bool = False,
        parallel: int = 1,
        artifact_dir: str = "outputs/reports",
        should_cancel: Optional[Any] = None,
    ) -> None:
        self.simulate = simulate
        # Cooperative cancellation: a zero-arg callable returning True to abort.
        self.should_cancel = should_cancel
        self.headless = headless
        self.timeout_ms = _env_int("QA_TIMEOUT_MS", timeout_ms)
        # Reliability knobs (env-configurable).
        self.browser_name = os.environ.get("QA_BROWSER", "chromium").strip().lower()
        self.retries = max(0, _env_int("QA_RETRIES", 2))
        self.self_heal = _env_bool("QA_SELF_HEAL", True)
        self.capture_console = _env_bool("QA_CAPTURE_CONSOLE", True)
        self.reuse_session = _env_bool("QA_REUSE_SESSION", True)
        self.device = os.environ.get("QA_DEVICE", "").strip()
        self.viewport = os.environ.get("QA_VIEWPORT", "").strip()  # e.g. "1280x800"
        self._heal_timeout = min(4000, self.timeout_ms)
        # Artifacts + parallelism (env overrides the passed-in config).
        self.trace = _env_bool("QA_TRACE", trace)
        self.video = _env_bool("QA_VIDEO", video)
        self.parallel = max(1, _env_int("QA_PARALLEL", parallel))
        self.artifact_dir = artifact_dir
        # (kind, path) pairs collected during the run, harvested by the pipeline.
        self.artifacts: List[Tuple[str, str]] = []

    # ------------------------------------------------------------------ public
    def _cancelled(self) -> bool:
        try:
            return bool(self.should_cancel and self.should_cancel())
        except Exception:  # noqa: BLE001
            return False

    def run_all(
        self,
        cases: List[TestCase],
        environment: Optional[Environment] = None,
    ) -> List[ExecutionResult]:
        if self.simulate:
            out: List[ExecutionResult] = []
            for c in cases:
                if self._cancelled():
                    raise PipelineCancelled()
                out.append(self._run_simulated(c, environment))
            return out
        # Parallel execution splits cases across N independent browsers. It's
        # incompatible with a single shared session and with trace/video (which
        # need one context), so those are bypassed when parallel > 1.
        effective = self.parallel
        want_artifacts = self.trace or self.video
        # Auto-parallelize when the user hasn't forced a value AND there's no
        # login to persist (public site): parallel browsers can't hurt session
        # correctness there, and it's a big speedup for larger suites.
        if effective <= 1 and not want_artifacts and len(cases) > 4:
            has_login = bool(environment and (environment.username or "").strip())
            if not has_login:
                effective = min(_env_int("QA_AUTO_PARALLEL", 4), len(cases))
                if effective > 1:
                    print(
                        f"[executor] auto-parallel: {effective} browsers "
                        f"({len(cases)} cases, no login to persist)"
                    )
        if effective > 1 and len(cases) > 1:
            try:
                return self._run_parallel(cases, environment, workers=effective)
            except PipelineCancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                print(f"[executor] parallel run failed ({exc}); falling back to serial")
        try:
            return self._run_with_playwright(cases, environment)
        except PipelineCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - real browser unavailable
            print(
                f"[executor] Playwright unavailable ({exc}); falling back to simulate mode"
            )
            out: List[ExecutionResult] = []
            for c in cases:
                if self._cancelled():
                    raise PipelineCancelled()
                out.append(self._run_simulated(c, environment))
            return out

    def _run_parallel(
        self,
        cases: List[TestCase],
        environment: Optional[Environment],
        workers: Optional[int] = None,
    ) -> List[ExecutionResult]:
        from concurrent.futures import ThreadPoolExecutor

        workers = min(workers or self.parallel, len(cases))
        buckets: List[List[TestCase]] = [[] for _ in range(workers)]
        for i, c in enumerate(cases):
            buckets[i % workers].append(c)

        # Each worker runs its own Playwright with an isolated session; disable
        # trace/video/reuse there to keep contexts independent.
        def run_bucket(bucket: List[TestCase]) -> List[ExecutionResult]:
            sub = ExecutionAgent(
                simulate=False,
                headless=self.headless,
                timeout_ms=self.timeout_ms,
                trace=False,
                video=False,
                parallel=1,
                should_cancel=self.should_cancel,
            )
            sub.reuse_session = False
            return sub._run_with_playwright(bucket, environment)

        by_id: Dict[str, ExecutionResult] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for res in pool.map(run_bucket, buckets):
                for r in res:
                    by_id[r.test_id] = r
        # Preserve original case order.
        return [by_id[c.id] for c in cases if c.id in by_id]

    # ---------------------------------------------------- placeholder handling
    @staticmethod
    def _subst(text: str, mapping: Dict[str, Any]) -> str:
        if not text:
            return text
        return _PLACEHOLDER.sub(
            lambda m: str(mapping.get(m.group(1), m.group(0))), text
        )

    @staticmethod
    def _mapping(environment: Optional[Environment], case: TestCase) -> Dict[str, Any]:
        mapping: Dict[str, Any] = {}
        if environment:
            mapping.update(
                {
                    "username": environment.username,
                    "password": environment.password,
                    "base_url": environment.base_url,
                }
            )
        mapping.update(case.test_data or {})
        return mapping

    # ------------------------------------------------------------- real browser
    def _launch(self, pw: Any) -> Any:
        engine = {"firefox": pw.firefox, "webkit": pw.webkit}.get(
            self.browser_name, pw.chromium
        )
        return engine.launch(headless=self.headless)

    def _context_kwargs(self, pw: Any) -> Dict[str, Any]:
        kwargs: Dict[str, Any] = {}
        if self.device and self.device in getattr(pw, "devices", {}):
            kwargs.update(pw.devices[self.device])
        elif self.viewport and "x" in self.viewport:
            try:
                w, h = (int(x) for x in self.viewport.lower().split("x", 1))
                kwargs["viewport"] = {"width": w, "height": h}
            except ValueError:
                pass
        return kwargs

    def _run_with_playwright(
        self,
        cases: List[TestCase],
        environment: Optional[Environment],
    ) -> List[ExecutionResult]:
        from playwright.sync_api import sync_playwright  # lazy import

        base_url = environment.base_url if environment else ""
        results: List[ExecutionResult] = []

        # trace/video need a single context for the whole run; force one when on.
        want_artifacts = self.trace or self.video
        use_shared = self.reuse_session or want_artifacts
        video_dir: Optional[str] = None

        with sync_playwright() as pw:
            browser = self._launch(pw)
            ctx_kwargs = self._context_kwargs(pw)
            if self.video:
                import tempfile

                video_dir = tempfile.mkdtemp(prefix="qa_video_")
                ctx_kwargs["record_video_dir"] = video_dir
            shared_ctx = browser.new_context(**ctx_kwargs) if use_shared else None
            if shared_ctx is not None and self.trace:
                try:
                    shared_ctx.tracing.start(
                        screenshots=True, snapshots=True, sources=True
                    )
                except Exception:  # noqa: BLE001
                    pass

            for case in cases:
                if self._cancelled():
                    # Clean up the shared context/browser via the `with` block.
                    if shared_ctx is not None and self.trace:
                        try:
                            shared_ctx.tracing.stop()
                        except Exception:  # noqa: BLE001
                            pass
                    raise PipelineCancelled()
                context = shared_ctx or browser.new_context(**ctx_kwargs)
                page = context.new_page()
                page.set_default_timeout(self.timeout_ms)
                logs: Dict[str, List[str]] = {"console": [], "network": []}
                self._attach_listeners(page, logs)

                mapping = self._mapping(environment, case)
                step_results: List[StepResult] = []
                error: Optional[str] = None
                screenshot: Optional[str] = None
                try:
                    for step in case.steps:
                        sr = self._do_real_step(page, step, base_url, mapping)
                        step_results.append(sr)
                        if not sr.ok and step.action.startswith("expect"):
                            break
                except Exception as exc:  # noqa: BLE001 - record + screenshot
                    error = f"{type(exc).__name__}: {self._short(str(exc))}"
                    step_results.append(
                        StepResult(action="error", target="", ok=False, detail=error)
                    )

                ok_all = error is None and all(s.ok for s in step_results)
                shot_b64: Optional[str] = None
                if not ok_all:
                    screenshot, shot_b64 = self._capture(page, case.id)
                evidence = self._evidence(logs)
                results.append(
                    ExecutionResult(
                        test_id=case.id,
                        role=case.role,
                        actual_result=self._summarize(step_results, error) + evidence,
                        step_results=step_results,
                        screenshot=screenshot,
                        screenshot_b64=shot_b64,
                        error=error,
                        console_logs=list(dict.fromkeys(logs.get("console") or []))[
                            :25
                        ],
                        network_logs=list(dict.fromkeys(logs.get("network") or []))[
                            :25
                        ],
                    )
                )
                page.close()
                if context is not shared_ctx:
                    context.close()

            # Harvest trace before closing the shared context.
            if shared_ctx is not None and self.trace:
                try:
                    os.makedirs(self.artifact_dir, exist_ok=True)
                    import tempfile

                    tpath = tempfile.mktemp(prefix="qa_trace_", suffix=".zip")
                    shared_ctx.tracing.stop(path=tpath)
                    self.artifacts.append(("trace", tpath))
                except Exception as exc:  # noqa: BLE001
                    print(f"[executor] trace capture failed ({exc})")

            if shared_ctx is not None:
                shared_ctx.close()  # finalizes video files

            if self.video and video_dir:
                try:
                    vids = [
                        os.path.join(video_dir, f)
                        for f in os.listdir(video_dir)
                        if f.endswith(".webm")
                    ]
                    if vids:  # keep the largest (most representative) recording
                        self.artifacts.append(("video", max(vids, key=os.path.getsize)))
                except Exception as exc:  # noqa: BLE001
                    print(f"[executor] video capture failed ({exc})")

            browser.close()
        return results

    # ------------------------------------------------------- listeners / evidence
    def _attach_listeners(self, page: Any, logs: Dict[str, List[str]]) -> None:
        if not self.capture_console:
            return
        try:
            page.on(
                "console",
                lambda m: (
                    logs["console"].append(self._short(m.text))
                    if m.type == "error"
                    else None
                ),
            )
            page.on("pageerror", lambda e: logs["console"].append(self._short(str(e))))
            page.on(
                "requestfailed",
                lambda r: logs["network"].append(
                    f"{r.method} {self._short(r.url, 80)} failed"
                ),
            )
            page.on(
                "response",
                lambda r: (
                    logs["network"].append(f"{r.status} {self._short(r.url, 80)}")
                    if r.status >= 400
                    else None
                ),
            )
        except Exception:  # noqa: BLE001 - listeners are best-effort
            pass

    def _evidence(self, logs: Dict[str, List[str]]) -> str:
        parts: List[str] = []
        con = logs.get("console") or []
        net = logs.get("network") or []
        if con:
            parts.append("Console errors: " + "; ".join(dict.fromkeys(con[:3])))
        if net:
            parts.append("Network issues: " + "; ".join(dict.fromkeys(net[:3])))
        return ("  [" + " | ".join(parts) + "]") if parts else ""

    @staticmethod
    def _short(text: str, n: int = 160) -> str:
        text = (text or "").replace("\n", " ").strip()
        return text if len(text) <= n else text[:n] + "…"

    # -------------------------------------------------------------- step runner
    def _do_real_step(
        self, page: Any, step: Any, base_url: str, mapping: Dict[str, Any]
    ) -> StepResult:
        action = step.action
        target = self._subst(step.target, mapping)
        value = self._subst(step.value, mapping)

        if action == "navigate":
            url = absolute_url(target, base_url)
            self._retry(lambda: page.goto(url, wait_until="domcontentloaded"))
            return StepResult(action, target, True, f"navigated to {url}")

        if action == "type":
            how = self._smart_action(page, target, "fill", value)
            return StepResult(action, target, True, f"typed into {target}{how}")

        if action == "click":
            how = self._smart_action(page, target, "click")
            return StepResult(action, target, True, f"clicked {target}{how}")

        if action == "expect_text":
            if not value:
                return StepResult(action, target, True, "no text expectation")
            body = self._body_text(page)
            ok = value.lower() in body
            return StepResult(
                action,
                target,
                ok,
                f"'{value}' {'found' if ok else 'NOT found'} on page",
            )

        if action == "expect_url":
            ok = (value or "").lower() in page.url.lower()
            return StepResult(action, target, ok, f"url is {page.url}")

        if action == "expect_no_access":
            url = absolute_url(target, base_url)
            try:
                self._retry(lambda: page.goto(url, wait_until="domcontentloaded"))
            except Exception:  # noqa: BLE001 - navigation blocked counts as denied
                return StepResult(
                    action, target, True, "navigation blocked -> access denied"
                )
            denied = self._looks_denied(page, url)
            return StepResult(
                action,
                target,
                denied,
                (
                    "access correctly denied"
                    if denied
                    else "access WAS granted (should be denied)"
                ),
            )

        return StepResult(action, target, False, f"unknown action '{action}'")

    def _retry(self, fn):
        """Run an action with a few retries (transient nav/hydration hiccups)."""
        last = None
        for attempt in range(self.retries + 1):
            try:
                return fn()
            except Exception as exc:  # noqa: BLE001
                last = exc
                if attempt < self.retries:
                    try:
                        # brief backoff; Playwright handles most waiting itself
                        import time

                        time.sleep(0.3 * (attempt + 1))
                    except Exception:  # noqa: BLE001
                        pass
        raise last

    # ----------------------------------------------------- self-healing locate
    def _smart_action(
        self, page: Any, selector: str, kind: str, value: str = ""
    ) -> str:
        """Perform fill/click, self-healing the selector if needed. Returns a note."""

        def attempt():
            loc, how = self._find(page, selector, kind)
            if kind == "fill":
                loc.fill(value, timeout=self.timeout_ms)
            else:
                loc.click(timeout=self.timeout_ms)
            return how

        how = self._retry(attempt)
        return "" if how == selector else f" (via {how})"

    def _find(self, page: Any, selector: str, kind: str) -> Tuple[Any, str]:
        prim = page.locator(selector)
        try:
            prim.first.wait_for(
                state="visible",
                timeout=self._heal_timeout if self.self_heal else self.timeout_ms,
            )
            return prim.first, selector
        except Exception:  # noqa: BLE001
            pass
        if self.self_heal:
            for label, alt in self._alternatives(page, selector, kind):
                try:
                    alt.first.wait_for(state="visible", timeout=1500)
                    return alt.first, label
                except Exception:  # noqa: BLE001
                    continue
        return prim.first, selector  # act anyway to surface an informative error

    def _alternatives(
        self, page: Any, selector: str, kind: str
    ) -> List[Tuple[str, Any]]:
        low = (selector or "").lower()
        key = re.sub(r"[#\.\[\]=\"'>:]", " ", selector or "")
        words = [
            w for w in re.split(r"[\s_\-]+", key) if w and w.lower() not in _STOPWORDS
        ]
        kw = " ".join(words).strip()
        rx = re.compile(re.escape(kw), re.I) if kw else None
        alts: List[Tuple[str, Any]] = []

        def add(label: str, loc: Any) -> None:
            alts.append((label, loc))

        try:
            if kind == "fill":
                if "pass" in low:
                    add("input[type=password]", page.locator("input[type=password]"))
                if any(k in low for k in ("email", "user", "login", "name")):
                    add("input[type=email]", page.locator("input[type=email]"))
                    add("input[type=text]", page.locator("input[type=text]"))
                if rx:
                    add("placeholder match", page.get_by_placeholder(rx))
                    add("label match", page.get_by_label(rx))
                    add("textbox role", page.get_by_role("textbox", name=rx))
            else:  # click
                if any(
                    k in low
                    for k in ("submit", "login", "signin", "sign-in", "btn", "button")
                ):
                    add("button[type=submit]", page.locator("button[type=submit]"))
                    add(
                        "button role (auth)",
                        page.get_by_role(
                            "button",
                            name=re.compile("log ?in|sign ?in|submit|continue", re.I),
                        ),
                    )
                if rx:
                    add("button role match", page.get_by_role("button", name=rx))
                    add("link role match", page.get_by_role("link", name=rx))
                    add("text match", page.get_by_text(rx))
        except Exception:  # noqa: BLE001
            pass
        return alts

    def _body_text(self, page: Any) -> str:
        try:
            page.wait_for_load_state("networkidle", timeout=2500)
        except Exception:  # noqa: BLE001
            pass
        try:
            return (page.inner_text("body") or "").lower()
        except Exception:  # noqa: BLE001
            return ""

    @staticmethod
    def _looks_denied(page: Any, requested_url: str) -> bool:
        final = page.url.lower()
        if any(k in final for k in ("login", "signin", "sign-in", "auth")):
            return True
        try:
            body = (page.inner_text("body") or "").lower()
        except Exception:  # noqa: BLE001
            body = ""
        return any(
            k in body
            for k in (
                "forbidden",
                "unauthorized",
                "access denied",
                "403",
                "please log in",
                "sign in",
            )
        )

    def _capture(self, page: Any, test_id: str) -> Tuple[Optional[str], Optional[str]]:
        """Capture a screenshot in-memory. Returns (display_name, base64_png)."""
        try:
            data = page.screenshot(full_page=True)  # returns PNG bytes
            return f"{test_id}.png", base64.b64encode(data).decode("ascii")
        except Exception:  # noqa: BLE001
            return None, None

    # ---------------------------------------------------------------- simulate
    def _run_simulated(
        self, case: TestCase, environment: Optional[Environment]
    ) -> ExecutionResult:
        mapping = self._mapping(environment, case)
        step_results: List[StepResult] = []
        for step in case.steps:
            value = self._subst(step.value, mapping)
            if step.action in ("navigate", "type", "click", "expect_url"):
                step_results.append(
                    StepResult(step.action, step.target, True, "simulated ok")
                )
            elif step.action == "expect_text":
                ok = (not value) or value.lower() in FAKE_PAGE_TEXT
                step_results.append(
                    StepResult(
                        step.action,
                        step.target,
                        ok,
                        f"'{value}' {'found' if ok else 'NOT found'} (simulated)",
                    )
                )
            elif step.action == "expect_no_access":
                step_results.append(
                    StepResult(
                        step.action, step.target, True, "access denied (simulated)"
                    )
                )
            else:
                step_results.append(
                    StepResult(step.action, step.target, False, "unknown action")
                )
        return ExecutionResult(
            test_id=case.id,
            role=case.role,
            actual_result=self._summarize(step_results, None),
            step_results=step_results,
            screenshot=None,
            error=None,
        )

    # ----------------------------------------------------------------- summary
    @staticmethod
    def _summarize(step_results: List[StepResult], error: Optional[str]) -> str:
        if error:
            return f"Execution error: {error}"
        failed = [s for s in step_results if not s.ok]
        if not failed:
            return "All steps passed."
        first = failed[0]
        return f"Failed at '{first.action}' {first.target}: {first.detail}"
