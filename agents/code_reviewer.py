"""Code Review Agent — deep LLM review of a GitHub repository's source.

Used by the pipeline when a GitHub repo is given but NO environment URL: instead
of driving a browser against a live site, it reads the repo's source files and
asks the LLM to find bugs, security risks, and missing tests. Findings are mapped
into the same TestCase / ExecutionResult / Verdict contracts so the existing
report and dashboard render them unchanged (each finding = one FAILED check).
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.llm import LLM
from parsers.github_source import get_file_text, list_source_files
from utils.schemas import ExecutionResult, StepResult, TestCase, Verdict

MAX_FILES = int(os.environ.get("GITHUB_REVIEW_MAX_FILES", "40"))
MAX_FILE_BYTES = int(os.environ.get("GITHUB_REVIEW_MAX_FILE_BYTES", "40000"))
MAX_BATCHES = int(os.environ.get("GITHUB_REVIEW_MAX_BATCHES", "12"))
_CHAR_BUDGET = 12000  # per-batch character budget sent to the model
_PER_FILE_CHARS = 8000

_SEV_TO_PRIORITY = {
    "Critical": "High",
    "High": "High",
    "Medium": "Medium",
    "Low": "Low",
}

REVIEW_SYSTEM = (
    "You are a senior software engineer doing a rigorous code review. You are given "
    "one or more source files from a repository. Identify concrete issues: bugs, "
    "security vulnerabilities, error-handling gaps, performance problems, and missing "
    "or inadequate tests. Only report real, actionable issues — do not invent problems. "
    "Respond with STRICT JSON of the form: "
    '{"findings":[{"file":"path","line":<int or 0>,"severity":"Critical|High|Medium|Low",'
    '"category":"Bug|Security|Performance|Maintainability|Missing Test","title":"short title",'
    '"detail":"what is wrong and why","recommendation":"how to fix"}]}. '
    "If a file is clean, simply omit it. Keep titles concise."
)


class CodeReviewAgent:
    def __init__(self, llm: LLM) -> None:
        self.llm = llm

    def review(
        self,
        url: str,
        token: Optional[str] = None,
        progress: Optional[Callable[[str], None]] = None,
    ) -> Tuple[List[TestCase], List[ExecutionResult], List[Verdict]]:
        progress = progress or (lambda _msg: None)
        listing = list_source_files(
            url, token=token, max_files=MAX_FILES, max_bytes=MAX_FILE_BYTES
        )
        owner, repo = listing["owner"], listing["repo"]
        files = listing["files"]
        repo_label = f"{owner}/{repo}"
        progress(
            f"[2/3] Code review: analyzing {len(files)} of {listing['total']} source files in {repo_label}"
        )

        if not files:
            return self._empty(
                repo_label, "No reviewable source files were found in this repository."
            )

        findings: List[Dict[str, Any]] = []
        reviewed_paths: List[str] = []
        for i, batch in enumerate(self._batches(owner, repo, files, token), start=1):
            if i > MAX_BATCHES:
                progress(
                    f"[2/3] Reached batch cap ({MAX_BATCHES}); stopping for cost control"
                )
                break
            progress(f"[2/3] Reviewing batch {i} ({len(batch)} file(s))")
            reviewed_paths.extend(b["path"] for b in batch)
            findings.extend(self._review_batch(batch))

        if not reviewed_paths:
            return self._empty(
                repo_label, "No reviewable source files were found in this repository."
            )

        clean = len(reviewed_paths) - len(
            {self._match_path(f.get("file", ""), reviewed_paths) for f in findings}
        )
        progress(
            f"[3/3] Code review complete — {len(findings)} finding(s) across "
            f"{len(reviewed_paths)} file(s); {max(clean, 0)} file(s) clean"
        )
        return self._to_records(findings, reviewed_paths, repo_label)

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
            entry = {"path": f["path"], "text": text}
            if batch and size + len(text) > _CHAR_BUDGET:
                yield batch
                batch, size = [], 0
            batch.append(entry)
            size += len(text)
        if batch:
            yield batch

    def _review_batch(self, batch: List[Dict[str, str]]) -> List[Dict[str, Any]]:
        blob = "\n\n".join(
            f"### FILE: {b['path']}\n```\n{b['text']}\n```" for b in batch
        )
        try:
            data = self.llm.complete(
                system=REVIEW_SYSTEM,
                user=f"Review these files and return the JSON described.\n\n{blob}",
                context={"task": "code_review"},
                stage="Code review",
            )
        except Exception as exc:  # noqa: BLE001 - one bad batch shouldn't kill the run
            print(f"[code-review] batch failed: {exc}")
            return []
        out = data.get("findings", []) if isinstance(data, dict) else []
        return [f for f in out if isinstance(f, dict) and f.get("title")]

    # ------------------------------------------------------------------ mapping
    _SEV_ORDER = {"Critical": 4, "High": 3, "Medium": 2, "Low": 1, "None": 0}

    @staticmethod
    def _match_path(finding_file: str, reviewed_paths: List[str]) -> str:
        """Best-effort match of a finding's file to a reviewed path.

        The model sometimes returns just a basename or a slightly different path;
        fall back to a basename/suffix match, else a synthetic bucket so the
        finding is never silently dropped.
        """
        ff = (finding_file or "").strip().lstrip("./")
        if not ff:
            return "(repository)"
        if ff in reviewed_paths:
            return ff
        base = ff.rsplit("/", 1)[-1]
        for p in reviewed_paths:
            if p == ff or p.endswith("/" + ff) or p.rsplit("/", 1)[-1] == base:
                return p
        return "(repository)"

    def _to_records(
        self, findings: List[Dict[str, Any]], reviewed_paths: List[str], repo_label: str
    ):
        # Group findings by the file they belong to.
        by_file: Dict[str, List[Dict[str, Any]]] = {}
        for f in findings:
            key = self._match_path(f.get("file", ""), reviewed_paths)
            by_file.setdefault(key, []).append(f)

        # One row per reviewed file (+ a synthetic bucket if needed): PASS when
        # clean, FAIL when the reviewer flagged issues.
        ordered = list(reviewed_paths)
        if "(repository)" in by_file and "(repository)" not in ordered:
            ordered.append("(repository)")

        cases: List[TestCase] = []
        results: List[ExecutionResult] = []
        verdicts: List[Verdict] = []
        for i, path in enumerate(ordered, start=1):
            tid = f"CR-{i:03d}"
            file_findings = by_file.get(path, [])
            if not file_findings:
                cases.append(
                    TestCase(
                        id=tid,
                        module="Code Review",
                        priority="Low",
                        scenario=f"Code review: {path}",
                        role="code-review",
                        description="No issues found in this file.",
                        preconditions=path,
                        acceptance_criteria=["No bugs, security, or quality issues"],
                        test_type="Code Review",
                        test_data={},
                        steps=[],
                        expected_result="No issues.",
                    )
                )
                results.append(
                    ExecutionResult(
                        test_id=tid,
                        actual_result="Reviewed — clean, no issues found.",
                        role="code-review",
                        step_results=[
                            StepResult(
                                action="review",
                                target=path,
                                ok=True,
                                detail="No issues found.",
                            )
                        ],
                    )
                )
                verdicts.append(
                    Verdict(
                        test_id=tid,
                        status="PASS",
                        reasoning="No issues found.",
                        role="code-review",
                        severity="None",
                        remarks="Clean.",
                    )
                )
                continue

            # File has findings → FAIL, worst severity wins, each finding a step.
            worst = "Low"
            steps: List[StepResult] = []
            lines: List[str] = []
            recs: List[str] = []
            for f in file_findings:
                sev = str(f.get("severity", "Medium")).title()
                if sev not in self._SEV_ORDER:
                    sev = "Medium"
                if self._SEV_ORDER[sev] > self._SEV_ORDER.get(worst, 0):
                    worst = sev
                title = str(f.get("title", "Issue"))
                cat = str(f.get("category", "Issue")) or "Issue"
                line = f.get("line", 0)
                detail = str(f.get("detail", ""))
                rec = str(f.get("recommendation", ""))
                loc = f"{path}:{line}" if line else path
                steps.append(
                    StepResult(
                        action=cat,
                        target=loc,
                        ok=False,
                        detail=f"[{sev}] {title} — {detail}",
                    )
                )
                lines.append(f"[{sev}] {cat}: {title} ({loc})")
                if rec:
                    recs.append(f"{title}: {rec}")

            cases.append(
                TestCase(
                    id=tid,
                    module="Code Review",
                    priority=_SEV_TO_PRIORITY.get(worst, "Medium"),
                    scenario=f"Code review: {path}",
                    role="code-review",
                    description=f"{len(file_findings)} issue(s) found in {path}.",
                    preconditions=path,
                    acceptance_criteria=recs or ["Address the issues listed"],
                    test_type="Code Review",
                    test_data={},
                    steps=[],
                    expected_result="No bugs, security, or quality issues in this file.",
                )
            )
            results.append(
                ExecutionResult(
                    test_id=tid,
                    actual_result=f"{len(file_findings)} issue(s): " + "; ".join(lines),
                    role="code-review",
                    step_results=steps,
                )
            )
            verdicts.append(
                Verdict(
                    test_id=tid,
                    status="FAIL",
                    reasoning="; ".join(lines),
                    role="code-review",
                    severity=worst,
                    remarks=" | ".join(recs) if recs else "See details.",
                )
            )
        return cases, results, verdicts

    def _empty(self, repo_label: str, message: str):
        tid = "CR-000"
        case = TestCase(
            id=tid,
            module="Code Review",
            priority="Low",
            scenario=f"Code review of {repo_label}",
            role="code-review",
            description=message,
            test_type="Code Review",
            expected_result="No issues.",
        )
        result = ExecutionResult(test_id=tid, actual_result=message, role="code-review")
        verdict = Verdict(
            test_id=tid,
            status="PASS",
            reasoning=message,
            role="code-review",
            severity="None",
            remarks="",
        )
        return [case], [result], [verdict]
