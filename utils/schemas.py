"""Shared data contracts for the multi-agent QA orchestrator.

These dataclasses are the *sacred contract* between agents: every agent speaks
in these shapes, so any agent (or its brain/browser) can be swapped without
breaking the others. Each class notes which agent produces it.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional

# Actions an executable test step may use. The Test Generator validates every
# generated step against this allow-list (hallucination defense).
ALLOWED_ACTIONS = (
    "navigate",
    "type",
    "click",
    "expect_text",
    "expect_url",
    "expect_no_access",  # role-access negative check (user must NOT reach a page)
)


class PipelineCancelled(Exception):
    """Raised to abort a running pipeline when the user cancels/terminates it.

    Defined here (a dependency-free module shared by the pipeline and the
    executor) so cancellation can be signalled from any stage without creating
    circular imports.
    """


class DocumentType(str, Enum):
    """Classification produced by the document parser / intake agent."""

    TEST_CASES = "test_cases"  # a finished test-case document -> run directly
    TEST_PLAN = "test_plan"    # requirements/prose -> generate cases from it
    UNKNOWN = "unknown"


@dataclass
class Environment:
    """A named target environment/role. Provided by the user via the web UI."""

    name: str
    role: str = "user"          # e.g. dev, admin, super_admin
    base_url: str = ""
    username: str = ""
    password: str = ""


@dataclass
class Scenario:
    """A single test scenario. Produced by Agent 1 (Intake / Document Understanding)."""

    id: str
    feature: str
    description: str
    priority: str = "Medium"
    role: Optional[str] = None
    module: str = "General"       # the functionality this scenario belongs to
    category: str = "Functional"  # angle tested: Functional|Negative|Edge|Boundary|Validation|Security|Permissions


@dataclass
class TestStep:
    """One executable browser action. Produced by Agent 2 (Test Generator).

    action must be one of ALLOWED_ACTIONS; anything else is dropped by the gate.
    """

    action: str
    target: str = ""
    value: str = ""


@dataclass
class TestCase:
    """A concrete, runnable test case. Produced by Agent 2 (Test Generator).

    Carries rich, execution-helping attributes (description, acceptance criteria,
    preconditions, type) derived from the functional document or the understood
    website module.
    """

    id: str
    module: str
    priority: str
    scenario: str
    role: Optional[str] = None
    description: str = ""
    preconditions: str = ""
    acceptance_criteria: List[str] = field(default_factory=list)
    test_type: str = "Functional"
    test_data: Dict[str, Any] = field(default_factory=dict)
    steps: List[TestStep] = field(default_factory=list)
    expected_result: str = ""


@dataclass
class StepResult:
    """Outcome of executing a single TestStep. Produced by Agent 3 (Execution)."""

    action: str
    target: str
    ok: bool
    detail: str = ""


@dataclass
class ExecutionResult:
    """Aggregate outcome of running a TestCase. Produced by Agent 3 (Execution)."""

    test_id: str
    actual_result: str
    role: Optional[str] = None
    step_results: List[StepResult] = field(default_factory=list)
    screenshot: Optional[str] = None       # display name only, e.g. "TC-001.png"
    screenshot_b64: Optional[str] = None   # PNG bytes (base64) - never written loose to disk
    error: Optional[str] = None
    # Structured evidence captured live in the browser (for the in-app viewer).
    console_logs: List[str] = field(default_factory=list)   # console/page errors
    network_logs: List[str] = field(default_factory=list)   # failed / 4xx-5xx requests


@dataclass
class Verdict:
    """PASS/FAIL/BLOCKED judgement. Produced by Agent 5 (Bug Analyzer, LLM-as-judge)."""

    test_id: str
    status: str                 # PASS | FAIL | BLOCKED
    reasoning: str
    role: Optional[str] = None
    severity: str = "None"      # Critical | High | Medium | Low | None
    remarks: str = ""
    # Failure triage (only populated for FAIL / BLOCKED): a plain-language root
    # cause and a concrete, actionable suggested fix. Empty for passing tests.
    root_cause: str = ""
    suggested_fix: str = ""


@dataclass
class CrawlResult:
    """Discovered structure of a target site. Produced by the Crawler Agent."""

    url: str
    pages: List[str] = field(default_factory=list)
    forms: List[Dict[str, Any]] = field(default_factory=list)
    links: List[str] = field(default_factory=list)
    inputs: List[Dict[str, Any]] = field(default_factory=list)


def to_dict(obj: Any) -> Any:
    """Recursively convert a dataclass (or list of them) into plain dicts.

    Used whenever an agent needs to serialize contracts for JSON logs, prompts,
    or the report layer.
    """

    if isinstance(obj, list):
        return [to_dict(item) for item in obj]
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    return obj
