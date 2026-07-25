"""Agent 5 - Bug Analyzer (LLM-as-judge).

Instead of generating content, the LLM evaluates an outcome: given expected vs
actual results it returns a structured PASS / FAIL / BLOCKED verdict with
reasoning and severity - grading open-ended results a plain == cannot.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

from core.llm import LLM
from utils.prompts import BUG_SYSTEM, BUG_USER
from utils.schemas import ExecutionResult, TestCase, Verdict


def _workers(default: int = 6) -> int:
    try:
        return max(1, int(os.environ.get("QA_ANALYZER_WORKERS", str(default))))
    except ValueError:
        return default


class BugAnalyzerAgent:
    def __init__(self, llm: LLM) -> None:
        self.llm = llm

    def analyze(
        self, cases: List[TestCase], results: List[ExecutionResult]
    ) -> List[Verdict]:
        """Judge each case (LLM-as-judge). The per-case verdicts are independent,
        so we fan them out across a thread pool — one slow reasoning call per
        case in series was the main source of latency. Order is preserved."""
        by_id: Dict[str, ExecutionResult] = {r.test_id: r for r in results}
        if not cases:
            return []
        n = min(_workers(), len(cases))
        if n <= 1:
            return [self._judge(case, by_id.get(case.id)) for case in cases]
        with ThreadPoolExecutor(max_workers=n) as pool:
            return list(pool.map(lambda c: self._judge(c, by_id.get(c.id)), cases))

    # ------------------------------------------------------------------ one case
    def _judge(self, case: TestCase, res: Optional[ExecutionResult]) -> Verdict:
        if res is None:
            return Verdict(
                test_id=case.id,
                role=case.role,
                status="BLOCKED",
                reasoning="No execution result was produced for this test.",
                severity="High",
                remarks="Not run",
            )

        execution_ok = res.error is None and all(s.ok for s in res.step_results)
        had_error = res.error is not None
        steps_desc = (
            "; ".join(f"{s.action} {s.target}".strip() for s in res.step_results)[:600]
            or "(none)"
        )
        failing = next((s for s in res.step_results if not s.ok), None)
        failing_desc = (
            f"{failing.action} {failing.target} — {failing.detail}".strip()
            if failing
            else "(none)"
        )
        data = self.llm.complete(
            system=BUG_SYSTEM,
            user=BUG_USER.format(
                test_id=case.id,
                expected=case.expected_result,
                actual=res.actual_result,
                steps=steps_desc,
                failing_step=failing_desc,
                had_error=had_error,
            ),
            context={
                "task": "verdict",
                "expected": case.expected_result,
                "actual": res.actual_result,
                "ok": execution_ok,
                "had_error": had_error,
            },
            stage="Bug analysis",
        )
        status = str(data.get("status", "FAIL")).upper()
        is_fail = status in ("FAIL", "BLOCKED")
        return Verdict(
            test_id=case.id,
            role=case.role,
            status=status,
            reasoning=str(data.get("reasoning", "")),
            severity=str(data.get("severity", "None")),
            remarks=str(data.get("remarks", "")),
            root_cause=str(data.get("root_cause", "")) if is_fail else "",
            suggested_fix=str(data.get("suggested_fix", "")) if is_fail else "",
        )
