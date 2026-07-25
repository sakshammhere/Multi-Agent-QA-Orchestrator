"""Smoke sweep agent.

Visits every page the crawler discovered and checks that it loads cleanly:
HTTP status < 400, no page/console errors, and a non-trivial body. Produces the
same TestCase / ExecutionResult / Verdict contracts as the main pipeline so its
findings land in the normal report and dashboard.

No LLM — this is a deterministic, evidence-based sweep. Bounded by QA_SMOKE_PAGES.
"""

from __future__ import annotations

import os
from typing import Any, List, Optional, Tuple

from utils.schemas import (
    Environment,
    ExecutionResult,
    StepResult,
    TestCase,
    TestStep,
    Verdict,
)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


class SmokeAgent:
    def __init__(self, headless: bool = True, timeout_ms: int = 15000) -> None:
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.max_pages = max(1, _env_int("QA_SMOKE_PAGES", 15))

    def run(
        self,
        crawl: Any,
        environment: Optional[Environment],
        start_index: int = 700,
    ) -> Tuple[List[TestCase], List[ExecutionResult], List[Verdict]]:
        pages = list(dict.fromkeys(getattr(crawl, "pages", []) or []))[: self.max_pages]
        if not pages:
            return [], [], []
        role = getattr(environment, "role", None)
        try:
            return self._sweep(pages, role, start_index)
        except Exception as exc:  # noqa: BLE001 - never break the run
            print(f"[smoke] sweep skipped ({exc})")
            return [], [], []

    def _sweep(self, pages: List[str], role: Optional[str], start_index: int):
        from playwright.sync_api import sync_playwright  # lazy import

        cases: List[TestCase] = []
        results: List[ExecutionResult] = []
        verdicts: List[Verdict] = []

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=self.headless)
            ctx = browser.new_context()
            page = ctx.new_page()
            page.set_default_timeout(self.timeout_ms)

            for n, url in enumerate(pages, start=start_index + 1):
                tid = f"TC-{n:03d}"
                console_errors: List[str] = []
                page.on(
                    "console",
                    lambda m, e=console_errors: (
                        e.append(m.text) if m.type == "error" else None
                    ),
                )
                page.on("pageerror", lambda err, e=console_errors: e.append(str(err)))

                status = None
                error = None
                steps: List[StepResult] = []
                try:
                    resp = page.goto(url, wait_until="domcontentloaded")
                    status = resp.status if resp else None
                    body_len = len((page.inner_text("body") or "").strip())
                    ok_status = status is None or status < 400
                    ok_body = body_len > 0
                    steps.append(
                        StepResult(
                            "navigate",
                            url,
                            ok_status,
                            f"HTTP {status if status is not None else 'n/a'}",
                        )
                    )
                    steps.append(
                        StepResult(
                            "expect_text",
                            "body",
                            ok_body,
                            f"page body has {body_len} chars",
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    error = f"{type(exc).__name__}: {exc}"
                    steps.append(StepResult("navigate", url, False, error))

                clean = (
                    error is None and all(s.ok for s in steps) and not console_errors
                )
                detail = f"Loaded {url} (HTTP {status})."
                if console_errors:
                    detail += " Console errors: " + "; ".join(
                        dict.fromkeys(console_errors[:3])
                    )
                shot_b64 = None
                shot_name = None
                if not clean:
                    try:
                        import base64

                        shot_b64 = base64.b64encode(
                            page.screenshot(full_page=True)
                        ).decode("ascii")
                        shot_name = f"{tid}.png"
                    except Exception:  # noqa: BLE001
                        pass

                cases.append(
                    TestCase(
                        id=tid,
                        module="Smoke",
                        priority="High",
                        scenario=f"Page loads cleanly: {url}",
                        role=role,
                        description=f"Open {url} and verify it responds without errors.",
                        preconditions="",
                        acceptance_criteria=[
                            "HTTP status < 400",
                            "No console/page errors",
                            "Body renders",
                        ],
                        test_type="Smoke",
                        test_data={},
                        steps=[TestStep("navigate", url, "")],
                        expected_result=f"{url} loads with no errors.",
                    )
                )
                results.append(
                    ExecutionResult(
                        test_id=tid,
                        role=role,
                        actual_result=detail,
                        step_results=steps,
                        screenshot=shot_name,
                        screenshot_b64=shot_b64,
                        error=error,
                    )
                )
                verdicts.append(
                    Verdict(
                        test_id=tid,
                        status="PASS" if clean else "FAIL",
                        role=role,
                        reasoning=detail,
                        severity=(
                            "None"
                            if clean
                            else (
                                "High"
                                if error or (status and status >= 500)
                                else "Medium"
                            )
                        ),
                        remarks=(
                            "Clean load." if clean else "Page did not load cleanly."
                        ),
                    )
                )
            ctx.close()
            browser.close()
        return cases, results, verdicts
