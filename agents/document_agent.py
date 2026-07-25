"""Agent 1 - Document Understanding.

Turns a functional test plan (plain text, or text extracted from an uploaded
document) into a clean list of structured Scenario objects. This is an
input -> LLM -> typed output agent (no loop, no tools) - and that is still an agent.

The dual-mode routing (uploaded finished cases vs. a plan vs. crawl-based
generation) is orchestrated in core/pipeline.py; this agent owns the
"understand a plan into scenarios" responsibility.
"""

from __future__ import annotations

from typing import Any, List, Optional

from core.llm import LLM
from utils.prompts import DOC_SYSTEM, DOC_USER
from utils.schemas import Scenario


class DocumentAgent:
    def __init__(self, llm: LLM) -> None:
        self.llm = llm

    def run(self, plan_text: str, role: Optional[str] = None) -> List[Scenario]:
        data = self.llm.complete(
            system=DOC_SYSTEM,
            user=DOC_USER.format(plan_text=plan_text),
            context={"task": "scenarios", "plan_text": plan_text},
            stage="Understanding",
        )
        scenarios: List[Scenario] = []
        for item in data.get("scenarios", []) or []:
            if not isinstance(item, dict):
                continue
            module = str(item.get("module", "") or item.get("feature", "") or "General")
            scenarios.append(
                Scenario(
                    id=str(item.get("id", f"SC-{len(scenarios) + 1:03d}")),
                    feature=str(item.get("feature", module)),
                    description=str(item.get("description", "")),
                    priority=str(item.get("priority", "Medium")),
                    role=role,
                    module=module,
                    category=str(item.get("category", "Functional")),
                )
            )
        return scenarios

    def scenarios_from_crawl(
        self, crawl: Any, role: Optional[str] = None
    ) -> List[Scenario]:
        """Generate-path helper: derive scenarios from a discovered site map."""

        scenarios: List[Scenario] = []

        def add(feature: str, description: str, priority: str = "Medium") -> None:
            scenarios.append(
                Scenario(
                    id=f"SC-{len(scenarios) + 1:03d}",
                    feature=feature,
                    description=description,
                    priority=priority,
                    role=role,
                    module=feature,
                )
            )

        add("Smoke", f"Open {crawl.url} and verify the home page loads.", "High")
        for form in getattr(crawl, "forms", []) or []:
            kind = (form.get("kind") or "form").lower()
            if "login" in kind or "sign" in kind:
                add(
                    "Login",
                    f"Submit the login form at {form.get('action', crawl.url)} and reach a logged-in page.",
                    "High",
                )
            elif "search" in kind:
                add("Search", "Use the search form and verify results are shown.")
            else:
                add(
                    "Form",
                    f"Fill and submit the {kind} form and verify a success state.",
                )
        for link in (getattr(crawl, "links", []) or [])[:5]:
            add("Navigation", f"Navigate to {link} and verify the page loads.", "Low")
        return scenarios
