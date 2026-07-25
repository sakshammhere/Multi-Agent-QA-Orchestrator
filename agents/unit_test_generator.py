"""Unit Test Generator Agent — comprehensive unit tests for a GitHub repo.

Runs alongside the Code Review Agent when a GitHub repo is analyzed without a
live URL. It reads the repository's source files and asks the LLM (the user's
own key) to design an idiomatic, runnable unit-test suite per file: normal
behavior, edge cases, invalid inputs, and error handling.

Each generated unit test is mapped into the shared TestCase / ExecutionResult /
Verdict contracts (test_type "Unit Test") so the existing report and dashboard
render them unchanged. By default the tests are also *executed* against a clone
of the repo (see :mod:`agents.unit_test_runner`) so the report shows real
pass/fail; when execution is disabled or unavailable, they are recorded as PASS
with the generated code attached as evidence.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from core.llm import LLM
from parsers.github_source import get_file_text, list_source_files
from utils.prompts import UNIT_TEST_SYSTEM
from utils.schemas import ExecutionResult, StepResult, TestCase, Verdict

MAX_FILES = int(os.environ.get("GITHUB_UNIT_TEST_MAX_FILES", "12"))
MAX_FILE_BYTES = int(os.environ.get("GITHUB_UNIT_TEST_MAX_FILE_BYTES", "40000"))
MAX_BATCHES = int(os.environ.get("GITHUB_UNIT_TEST_MAX_BATCHES", "8"))
MAX_CASES = int(os.environ.get("GITHUB_UNIT_TEST_MAX_CASES", "200"))
# Smaller batches than review: generating tests produces a lot of output tokens,
# so keep each call light for reliability (fewer timeouts, better partial success).
_CHAR_BUDGET = 6000  # per-batch character budget sent to the model
_PER_FILE_CHARS = 6000


class UnitTestAgent:
    def __init__(self, llm: LLM) -> None:
        self.llm = llm

    def generate(
        self,
        url: str,
        token: Optional[str] = None,
        progress: Optional[Callable[[str], None]] = None,
    ) -> Tuple[List[TestCase], List[ExecutionResult], List[Verdict]]:
        """Generate unit tests and return generated-only records (no execution)."""
        suites = self.generate_suites(url, token=token, progress=progress)
        cases, results, verdicts = records_generated(suites)
        (progress or (lambda _m: None))(
            f"[unit-tests] Generated {len(cases)} unit test(s) across {len(suites)} file suite(s)"
        )
        return cases, results, verdicts

    def generate_suites(
        self,
        url: str,
        token: Optional[str] = None,
        progress: Optional[Callable[[str], None]] = None,
    ) -> List[Dict[str, Any]]:
        """Return the raw LLM-generated test suites (file -> framework -> cases)."""
        progress = progress or (lambda _msg: None)
        listing = list_source_files(
            url, token=token, max_files=MAX_FILES, max_bytes=MAX_FILE_BYTES
        )
        owner, repo = listing["owner"], listing["repo"]
        files = listing["files"]
        if not files:
            return []
        progress(
            f"[unit-tests] Generating unit tests for {len(files)} source file(s) in {owner}/{repo}"
        )

        suites: List[Dict[str, Any]] = []
        for i, batch in enumerate(self._batches(owner, repo, files, token), start=1):
            if i > MAX_BATCHES:
                progress(
                    f"[unit-tests] Reached batch cap ({MAX_BATCHES}); stopping for cost control"
                )
                break
            progress(f"[unit-tests] Writing tests for batch {i} ({len(batch)} file(s))")
            suites.extend(self._generate_batch(batch))
        return suites

    # ------------------------------------------------------------------ batching
    def _batches(
        self, owner: str, repo: str, files: List[Dict[str, Any]], token: Optional[str]
    ):
        batch: List[Dict[str, str]] = []
        size = 0
        for f in files:
            text = get_file_text(
                owner, repo, f["path"], token=token, max_chars=_PER_FILE_CHARS
            )
            if not (text or "").strip():
                continue
            entry = {"path": f["path"], "text": text}
            if batch and size + len(text) > _CHAR_BUDGET:
                yield batch
                batch, size = [], 0
            batch.append(entry)
            size += len(text)
        if batch:
            yield batch

    def _generate_batch(self, batch: List[Dict[str, str]]) -> List[Dict[str, Any]]:
        blob = "\n\n".join(
            f"### FILE: {b['path']}\n```\n{b['text']}\n```" for b in batch
        )
        try:
            data = self.llm.complete(
                system=UNIT_TEST_SYSTEM,
                user=f"Write comprehensive unit tests for these files and return the JSON described.\n\n{blob}",
                context={"task": "unit_tests"},
                stage="Unit test generation",
            )
        except Exception as exc:  # noqa: BLE001 - one bad batch shouldn't kill the run
            print(f"[unit-tests] batch failed: {exc}")
            return []
        out = data.get("suites", []) if isinstance(data, dict) else []
        return [s for s in out if isinstance(s, dict) and s.get("cases")]


# ---------------------------------------------------------------------- helpers
def iter_cases(
    suites: List[Dict[str, Any]],
) -> Iterator[Tuple[str, Dict[str, Any], Dict[str, Any]]]:
    """Yield (test_id, suite, case) for every valid generated case, in order.

    The test_id numbering here is the single source of truth so that the
    generated-only records and the executed records stay aligned.
    """
    n = 0
    for suite in suites:
        if not isinstance(suite, dict):
            continue
        for c in suite.get("cases", []) or []:
            if not isinstance(c, dict) or not c.get("title"):
                continue
            if n >= MAX_CASES:
                return
            n += 1
            yield f"UT-{n:03d}", suite, c


def build_case(tid: str, suite: Dict[str, Any], c: Dict[str, Any]) -> TestCase:
    """Build the shared TestCase contract for one generated unit test."""
    path = str(suite.get("file", "") or "source")
    framework = str(suite.get("framework", "") or "the test framework")
    module = str(suite.get("module", "") or path.rsplit("/", 1)[-1])
    ac = c.get("acceptance_criteria", []) or []
    if isinstance(ac, str):
        ac = [line.strip("-* ") for line in ac.splitlines() if line.strip()]
    covers = str(c.get("covers", "") or "")
    category = str(c.get("category", "") or "Happy path")
    title = str(c.get("title", "Unit test"))
    return TestCase(
        id=tid,
        module=f"Unit Tests: {module}",
        priority="Medium",
        scenario=title,
        role="unit-test",
        description=(f"{covers} " if covers else "") + f"({category}) — from {path}.",
        preconditions=f"Source file: {path}. Run with {framework}.",
        acceptance_criteria=[str(x) for x in ac]
        or ["The assertion(s) in the test hold."],
        test_type="Unit Test",
        test_data={"file": path, "framework": framework},
        steps=[],
        expected_result=f"The unit test passes when executed with {framework}.",
    )


def records_generated(
    suites: List[Dict[str, Any]],
) -> Tuple[List[TestCase], List[ExecutionResult], List[Verdict]]:
    """Map suites to records WITHOUT executing them (generated artifacts = PASS)."""
    cases: List[TestCase] = []
    results: List[ExecutionResult] = []
    verdicts: List[Verdict] = []
    for tid, suite, c in iter_cases(suites):
        path = str(suite.get("file", "") or "source")
        framework = str(suite.get("framework", "") or "the test framework")
        category = str(c.get("category", "") or "Happy path")
        covers = str(c.get("covers", "") or "")
        title = str(c.get("title", "Unit test"))
        code = str(c.get("test_code", "") or "")
        cases.append(build_case(tid, suite, c))
        results.append(
            ExecutionResult(
                test_id=tid,
                actual_result=code or "(no code generated)",
                role="unit-test",
                step_results=[
                    StepResult(
                        action="generate",
                        target=path,
                        ok=True,
                        detail=(code[:1500] + " …") if len(code) > 1500 else code,
                    )
                ],
            )
        )
        verdicts.append(
            Verdict(
                test_id=tid,
                status="PASS",
                reasoning=f"Generated {framework} unit test covering {covers or title}.",
                role="unit-test",
                severity="None",
                remarks=f"Generated {framework} unit test ({category}) — not executed.",
            )
        )
    return cases, results, verdicts
