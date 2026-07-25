"""Accessibility (a11y) agent.

Injects axe-core (the industry-standard accessibility engine) into each crawled
page and reports WCAG violations. One TestCase per page: PASS when no serious/
critical violations are found, FAIL otherwise, with the specific rules listed as
evidence. Results use the standard contracts so they appear in the report.

axe-core is loaded from a CDN at runtime (no bundled dependency). If it can't be
loaded (offline/CSP), the page is marked BLOCKED rather than failing the run.
Bounded by QA_A11Y_PAGES.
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

AXE_CDN = os.environ.get(
    "QA_AXE_URL", "https://cdnjs.cloudflare.com/ajax/libs/axe-core/4.10.2/axe.min.js"
)

_AXE_RUN = """
async () => {
  const opts = { runOnly: ['wcag2a', 'wcag2aa'] };
  const res = await window.axe.run(document, opts);
  return res.violations.map(v => ({
    id: v.id, impact: v.impact, help: v.help, nodes: v.nodes.length,
  }));
}
"""


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


class A11yAgent:
    def __init__(self, headless: bool = True, timeout_ms: int = 20000) -> None:
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.max_pages = max(1, _env_int("QA_A11Y_PAGES", 8))

    def run(
        self,
        crawl: Any,
        environment: Optional[Environment],
        start_index: int = 800,
    ) -> Tuple[List[TestCase], List[ExecutionResult], List[Verdict]]:
        pages = list(dict.fromkeys(getattr(crawl, "pages", []) or []))[: self.max_pages]
        if not pages:
            return [], [], []
        role = getattr(environment, "role", None)
        try:
            return self._audit(pages, role, start_index)
        except Exception as exc:  # noqa: BLE001
            print(f"[a11y] audit skipped ({exc})")
            return [], [], []

    def _audit(self, pages: List[str], role: Optional[str], start_index: int):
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
                steps: List[StepResult] = []
                error: Optional[str] = None
                violations: List[dict] = []
                blocked = False
                try:
                    page.goto(url, wait_until="domcontentloaded")
                    steps.append(StepResult("navigate", url, True, "opened page"))
                    try:
                        page.add_script_tag(url=AXE_CDN)
                        page.wait_for_function("() => !!window.axe", timeout=8000)
                    except Exception:  # noqa: BLE001
                        blocked = True
                        steps.append(
                            StepResult(
                                "inject",
                                "axe-core",
                                False,
                                "could not load axe-core (offline/CSP)",
                            )
                        )
                    if not blocked:
                        violations = page.evaluate(_AXE_RUN) or []
                        steps.append(
                            StepResult(
                                "audit",
                                "axe-core",
                                True,
                                f"{len(violations)} rule(s) with issues",
                            )
                        )
                except Exception as exc:  # noqa: BLE001
                    error = f"{type(exc).__name__}: {exc}"
                    steps.append(StepResult("navigate", url, False, error))

                serious = [
                    v
                    for v in violations
                    if (v.get("impact") in ("serious", "critical"))
                ]
                if error or blocked:
                    status, severity, remark = (
                        "BLOCKED",
                        "None",
                        "Could not run accessibility audit.",
                    )
                elif serious:
                    status, severity = "FAIL", (
                        "High"
                        if any(v.get("impact") == "critical" for v in serious)
                        else "Medium"
                    )
                    remark = "; ".join(
                        f"{v['id']} ({v.get('impact')}, {v.get('nodes')} nodes)"
                        for v in serious[:5]
                    )
                elif violations:
                    status, severity = "PASS", "Low"
                    remark = "Minor issues only: " + "; ".join(
                        v["id"] for v in violations[:5]
                    )
                else:
                    status, severity, remark = (
                        "PASS",
                        "None",
                        "No WCAG 2 A/AA violations detected.",
                    )

                detail = (
                    f"Accessibility audit of {url}: {len(violations)} rule(s) flagged."
                )
                if violations:
                    detail += " " + "; ".join(
                        f"{v['id']}[{v.get('impact')}]" for v in violations[:6]
                    )

                cases.append(
                    TestCase(
                        id=tid,
                        module="Accessibility",
                        priority="Medium",
                        scenario=f"WCAG 2 A/AA compliance: {url}",
                        role=role,
                        description=f"Run axe-core against {url} and flag serious/critical violations.",
                        preconditions="",
                        acceptance_criteria=["No serious or critical WCAG violations"],
                        test_type="Accessibility",
                        test_data={},
                        steps=[TestStep("navigate", url, "")],
                        expected_result="No serious/critical accessibility violations.",
                    )
                )
                results.append(
                    ExecutionResult(
                        test_id=tid,
                        role=role,
                        actual_result=detail,
                        step_results=steps,
                        error=error,
                    )
                )
                verdicts.append(
                    Verdict(
                        test_id=tid,
                        status=status,
                        role=role,
                        reasoning=detail,
                        severity=severity,
                        remarks=remark,
                    )
                )
            ctx.close()
            browser.close()
        return cases, results, verdicts
