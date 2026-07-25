"""Agent 2 - Test Case Generator.

Turns scenarios into concrete, runnable TestCases. The core reliability trick is
the VALIDATION GATE: every generated step is checked against ALLOWED_ACTIONS and
anything else is silently dropped. We never trust raw model output.

Also builds access-matrix tests across roles (a role must NOT reach another
role's protected URL) and can map already-finished case dicts into TestCases.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from core.llm import LLM
from utils.prompts import GEN_DOM_CONTEXT, GEN_SYSTEM, GEN_USER
from utils.schemas import ALLOWED_ACTIONS, Scenario, TestCase, TestStep, to_dict


class TestGeneratorAgent:
    def __init__(self, llm: LLM) -> None:
        self.llm = llm

    def run(
        self,
        scenarios: List[Scenario],
        base_url: str,
        role: Optional[str] = None,
        crawl: Any = None,
    ) -> List[TestCase]:
        scen_dicts = to_dict(scenarios)
        data = self.llm.complete(
            system=GEN_SYSTEM,
            user=GEN_USER.format(
                base_url=base_url,
                role=role or "user",
                scenarios_json=json.dumps(scen_dicts),
                dom_context=self._dom_context(crawl),
            ),
            context={
                "task": "testcases",
                "scenarios": scen_dicts,
                "base_url": base_url,
                "role": role,
            },
            stage="Test generation",
        )
        cases: List[TestCase] = []
        for raw in data.get("test_cases", []) or []:
            if not isinstance(raw, dict):
                continue
            case = self._build_case(raw, role)
            if case.steps:  # skip cases left with zero valid steps
                cases.append(case)
        return cases

    # ------------------------------------------------------- DOM-grounded hints
    @staticmethod
    def _dom_context(crawl: Any) -> str:
        """Build a compact list of real selectors discovered by the crawler."""
        if not crawl:
            return "\n"
        inputs = getattr(crawl, "inputs", None) or []
        if not inputs:
            return "\n"
        hints: List[Dict[str, str]] = []
        for i in inputs[:30]:
            if not isinstance(i, dict):
                continue
            sel = i.get("selector")
            if not sel:
                continue
            hints.append(
                {
                    "selector": sel,
                    "type": i.get("type", "text"),
                    "name": i.get("name", ""),
                    "placeholder": i.get("placeholder", ""),
                }
            )
        if not hints:
            return "\n"
        return GEN_DOM_CONTEXT.format(dom_json=json.dumps(hints, ensure_ascii=False))

    # --------------------------------------------------------- validation gate
    def _build_case(self, raw: Dict[str, Any], role: Optional[str]) -> TestCase:
        steps: List[TestStep] = []
        for step in raw.get("steps", []) or []:
            if not isinstance(step, dict):
                continue
            action = str(step.get("action", "")).strip().lower()
            if action not in ALLOWED_ACTIONS:  # THE GATE - drop hallucinated actions
                continue
            steps.append(
                TestStep(
                    action=action,
                    target=str(step.get("target", "")),
                    value=str(step.get("value", "")),
                )
            )
        ac = raw.get("acceptance_criteria", []) or []
        if isinstance(ac, str):
            ac = [line.strip("-* ") for line in ac.splitlines() if line.strip()]
        return TestCase(
            id=str(raw.get("id", "TC-000")),
            module=str(raw.get("module", "General")),
            priority=str(raw.get("priority", "Medium")),
            scenario=str(raw.get("scenario", "")),
            role=role,
            description=str(raw.get("description", "")),
            preconditions=str(raw.get("preconditions", "")),
            acceptance_criteria=[str(x) for x in ac],
            test_type=str(raw.get("test_type", "Functional")),
            test_data=raw.get("test_data", {}) or {},
            steps=steps,
            expected_result=str(raw.get("expected_result", "")),
        )

    # ---------------------------------------------------- finished-cases mapper
    def from_dicts(
        self, case_dicts: List[Dict[str, Any]], role: Optional[str] = None
    ) -> List[TestCase]:
        """Map already-structured case dicts (from an uploaded doc) into TestCases,
        applying the same validation gate."""

        cases: List[TestCase] = []
        for raw in case_dicts or []:
            case = self._build_case(raw, role)
            if case.steps:
                cases.append(case)
        return cases

    # --------------------------------------------------------- access matrix
    @staticmethod
    def access_matrix_cases(
        environments: List[Any],
        current_role: str,
        current_base_url: str,
        start_index: int = 900,
    ) -> List[TestCase]:
        """Negative access tests: the current role must NOT reach OTHER roles'
        higher-privilege base URLs. One expect_no_access case per other role."""

        cases: List[TestCase] = []
        i = start_index
        for env in environments:
            other_role = getattr(env, "role", "")
            other_url = getattr(env, "base_url", "")
            if (
                not other_url
                or other_role == current_role
                or other_url == current_base_url
            ):
                continue
            i += 1
            cases.append(
                TestCase(
                    id=f"TC-{i:03d}",
                    module="Access Control",
                    priority="High",
                    scenario=f"Role '{current_role}' must NOT access the '{other_role}' area ({other_url}).",
                    role=current_role,
                    description=f"Confirm that a user with role '{current_role}' is denied access to the '{other_role}' area at {other_url}.",
                    preconditions=f"A user is authenticated with role '{current_role}'.",
                    acceptance_criteria=[
                        f"Navigating to {other_url} does not expose '{other_role}' functionality.",
                        "The user is redirected to login or shown an access-denied/forbidden response.",
                    ],
                    test_type="Access Control",
                    test_data={},
                    steps=[
                        TestStep(action="expect_no_access", target=other_url, value="")
                    ],
                    expected_result=f"Access to {other_url} is denied for role '{current_role}'.",
                )
            )
        return cases
