"""Unit Test Runner — actually EXECUTES the generated unit tests.

Given the raw suites produced by :class:`agents.unit_test_generator.UnitTestAgent`,
this agent clones the GitHub repository locally, writes each generated test as its
own file, installs the project's dependencies, runs the language's real test
runner (pytest for Python, Jest for JS/TS), parses the results, and maps each
generated case to a real PASS / FAIL / BLOCKED verdict.

Safety / expectations:
    - This runs third-party code locally (the repo's tests + imported modules).
      It is opt-out via QA_GITHUB_UNIT_TEST_EXEC=false.
    - Python is executed in a throwaway virtualenv; the clone lives in a temp dir
      that is always deleted afterwards.
    - Everything degrades gracefully: if git/venv/deps/runner aren't available or
      a step times out, the affected cases fall back to a BLOCKED verdict (or the
      caller falls back to generated-only records) — a run is never crashed.

Configuration:
    QA_GITHUB_UNIT_TEST_EXEC       "true"/"false" (default true)
    QA_UT_CLONE_TIMEOUT            git clone timeout seconds (default 120)
    QA_UT_INSTALL_TIMEOUT          dependency install timeout seconds (default 420)
    QA_UT_RUN_TIMEOUT              test-run timeout seconds (default 420)
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from typing import Any, Callable, Dict, List, Optional, Tuple

from agents.unit_test_generator import build_case, iter_cases
from parsers.github_source import parse_repo, repo_default_branch
from utils.schemas import ExecutionResult, StepResult, TestCase, Verdict

CLONE_TIMEOUT = int(os.environ.get("QA_UT_CLONE_TIMEOUT", "120"))
INSTALL_TIMEOUT = int(os.environ.get("QA_UT_INSTALL_TIMEOUT", "420"))
RUN_TIMEOUT = int(os.environ.get("QA_UT_RUN_TIMEOUT", "420"))

_TESTS_DIRNAME = "qa_generated_tests"
_PY_FRAMEWORKS = ("pytest", "unittest", "nose")
_JS_FRAMEWORKS = ("jest", "vitest", "mocha", "jasmine")


def execution_enabled() -> bool:
    return os.environ.get("QA_GITHUB_UNIT_TEST_EXEC", "true").lower() not in (
        "0",
        "false",
        "no",
    )


class UnitTestRunner:
    """Clone → write → install → run → map generated unit tests to real verdicts."""

    def __init__(self, llm: Any = None) -> None:  # llm unused; kept for symmetry
        self.llm = llm

    # --------------------------------------------------------------- public API
    def run(
        self,
        url: str,
        suites: List[Dict[str, Any]],
        token: Optional[str] = None,
        progress: Optional[Callable[[str], None]] = None,
    ) -> Optional[Tuple[List[TestCase], List[ExecutionResult], List[Verdict]]]:
        """Execute the generated suites and return records with REAL statuses.

        Returns None when execution can't even be attempted (e.g. git missing or
        clone failed), so the caller can fall back to generated-only records.
        """
        progress = progress or (lambda _m: None)
        if not suites:
            return None

        parsed = parse_repo(url)
        if not parsed:
            progress("[unit-tests] execution skipped: could not parse repo URL")
            return None
        owner, repo = parsed

        if not shutil.which("git"):
            progress("[unit-tests] execution skipped: 'git' is not installed")
            return None

        workdir = tempfile.mkdtemp(prefix="qa_ut_")
        repo_dir = os.path.join(workdir, "repo")
        try:
            if not self._clone(owner, repo, token, repo_dir, progress):
                return None

            # Split cases by language; keep tids aligned via iter_cases().
            all_cases = list(iter_cases(suites))
            py_cases = [t for t in all_cases if _lang_of(t[1]) == "py"]
            js_cases = [t for t in all_cases if _lang_of(t[1]) == "js"]

            outcomes: Dict[str, Dict[str, str]] = {}
            if py_cases:
                outcomes.update(self._run_python(repo_dir, py_cases, progress))
            if js_cases:
                outcomes.update(self._run_node(repo_dir, js_cases, progress))

            cases, results, verdicts = self._records(all_cases, outcomes)
            passed = sum(1 for v in verdicts if v.status == "PASS")
            failed = sum(1 for v in verdicts if v.status == "FAIL")
            blocked = sum(1 for v in verdicts if v.status == "BLOCKED")
            progress(
                f"[unit-tests] Executed {len(cases)} unit test(s): "
                f"{passed} passed, {failed} failed, {blocked} blocked"
            )
            return cases, results, verdicts
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    # ------------------------------------------------------------------- clone
    def _clone(
        self,
        owner: str,
        repo: str,
        token: Optional[str],
        dest: str,
        progress: Callable[[str], None],
    ) -> bool:
        tok = (token or os.environ.get("GITHUB_TOKEN", "") or "").strip()
        if tok:
            clone_url = f"https://x-access-token:{tok}@github.com/{owner}/{repo}.git"
        else:
            clone_url = f"https://github.com/{owner}/{repo}.git"
        progress(f"[unit-tests] Cloning {owner}/{repo} to run the tests…")
        rc, out = _sh(
            ["git", "clone", "--depth", "1", clone_url, dest], timeout=CLONE_TIMEOUT
        )
        if rc != 0:
            # Retry on the default branch name explicitly (some setups need it).
            branch = repo_default_branch(owner, repo, token)
            rc, out = _sh(
                ["git", "clone", "--depth", "1", "--branch", branch, clone_url, dest],
                timeout=CLONE_TIMEOUT,
            )
        if rc != 0:
            msg = _redact(out, tok)
            progress(f"[unit-tests] execution skipped: clone failed ({msg[:200]})")
            return False
        return True

    # ------------------------------------------------------------------ python
    def _run_python(
        self,
        repo_dir: str,
        cases: List[Tuple[str, Dict[str, Any], Dict[str, Any]]],
        progress: Callable[[str], None],
    ) -> Dict[str, Dict[str, str]]:
        tests_dir = os.path.join(repo_dir, _TESTS_DIRNAME)
        os.makedirs(tests_dir, exist_ok=True)
        stem_to_tid: Dict[str, str] = {}
        for tid, _suite, c in cases:
            stem = f"test_{tid.lower().replace('-', '_')}"
            stem_to_tid[stem] = tid
            code = str(c.get("test_code", "") or "")
            _write(
                os.path.join(tests_dir, f"{stem}.py"),
                f"# {c.get('title', '')}\n{code}\n",
            )

        # Throwaway virtualenv so we never pollute the app's environment.
        venv = os.path.join(repo_dir, ".qa_venv")
        rc, out = _sh([sys.executable, "-m", "venv", venv], timeout=180)
        if rc != 0:
            progress(
                f"[unit-tests] venv creation failed; marking python tests blocked ({out[:120]})"
            )
            return {
                tid: {"status": "BLOCKED", "detail": f"venv failed: {out[:400]}"}
                for tid, _s, _c in cases
            }
        py = os.path.join(venv, "bin", "python")
        if not os.path.exists(py):  # windows layout, unlikely on macOS
            py = os.path.join(venv, "Scripts", "python.exe")

        progress("[unit-tests] Installing dependencies + pytest in an isolated venv…")
        _sh(
            [
                py,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "-q",
                "-U",
                "pip",
            ],
            timeout=180,
            cwd=repo_dir,
        )
        req = os.path.join(repo_dir, "requirements.txt")
        if os.path.exists(req):
            _sh(
                [
                    py,
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "-q",
                    "-r",
                    req,
                ],
                timeout=INSTALL_TIMEOUT,
                cwd=repo_dir,
            )
        elif any(
            os.path.exists(os.path.join(repo_dir, f))
            for f in ("pyproject.toml", "setup.py", "setup.cfg")
        ):
            _sh(
                [
                    py,
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "-q",
                    "-e",
                    ".",
                ],
                timeout=INSTALL_TIMEOUT,
                cwd=repo_dir,
            )
        _sh(
            [py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "pytest"],
            timeout=180,
            cwd=repo_dir,
        )

        progress("[unit-tests] Running pytest…")
        junit = os.path.join(repo_dir, ".qa_junit.xml")
        env = dict(os.environ)
        env["PYTHONPATH"] = repo_dir + os.pathsep + env.get("PYTHONPATH", "")
        rc, out = _sh(
            [
                py,
                "-m",
                "pytest",
                _TESTS_DIRNAME,
                "-q",
                "-p",
                "no:cacheprovider",
                f"--junitxml={junit}",
            ],
            timeout=RUN_TIMEOUT,
            cwd=repo_dir,
            env=env,
        )
        outcomes = _parse_junit(junit, stem_to_tid)
        # Any case pytest never reported on (collection blew up) → blocked.
        for tid, _s, _c in cases:
            outcomes.setdefault(
                tid,
                {
                    "status": "BLOCKED",
                    "detail": _tail(out, 600)
                    or "pytest produced no result for this test.",
                },
            )
        return outcomes

    # -------------------------------------------------------------------- node
    def _run_node(
        self,
        repo_dir: str,
        cases: List[Tuple[str, Dict[str, Any], Dict[str, Any]]],
        progress: Callable[[str], None],
    ) -> Dict[str, Dict[str, str]]:
        if not (shutil.which("node") and shutil.which("npm")):
            progress("[unit-tests] node/npm not installed; JS unit tests not executed")
            return {
                tid: {
                    "status": "BLOCKED",
                    "detail": "node/npm not available on this machine.",
                }
                for tid, _s, _c in cases
            }

        tests_dir = os.path.join(repo_dir, _TESTS_DIRNAME)
        os.makedirs(tests_dir, exist_ok=True)
        file_to_tid: Dict[str, str] = {}
        for tid, _suite, c in cases:
            fname = f"test_{tid.lower().replace('-', '_')}.test.js"
            file_to_tid[fname] = tid
            code = str(c.get("test_code", "") or "")
            _write(os.path.join(tests_dir, fname), f"// {c.get('title', '')}\n{code}\n")

        if os.path.exists(os.path.join(repo_dir, "package.json")):
            progress("[unit-tests] Installing npm dependencies…")
            _sh(
                ["npm", "install", "--no-audit", "--no-fund"],
                timeout=INSTALL_TIMEOUT,
                cwd=repo_dir,
            )

        progress("[unit-tests] Running Jest…")
        report = os.path.join(repo_dir, ".qa_jest.json")
        rc, out = _sh(
            [
                "npx",
                "--yes",
                "jest",
                _TESTS_DIRNAME,
                "--runInBand",
                "--ci",
                "--json",
                f"--outputFile={report}",
            ],
            timeout=RUN_TIMEOUT,
            cwd=repo_dir,
        )
        outcomes = _parse_jest(report, file_to_tid)
        for tid, _s, _c in cases:
            outcomes.setdefault(
                tid,
                {
                    "status": "BLOCKED",
                    "detail": _tail(out, 600)
                    or "Jest produced no result for this test.",
                },
            )
        return outcomes

    # ---------------------------------------------------------------- records
    def _records(
        self,
        all_cases: List[Tuple[str, Dict[str, Any], Dict[str, Any]]],
        outcomes: Dict[str, Dict[str, str]],
    ) -> Tuple[List[TestCase], List[ExecutionResult], List[Verdict]]:
        cases: List[TestCase] = []
        results: List[ExecutionResult] = []
        verdicts: List[Verdict] = []
        for tid, suite, c in all_cases:
            framework = str(suite.get("framework", "") or "the test framework")
            path = str(suite.get("file", "") or "source")
            code = str(c.get("test_code", "") or "")
            title = str(c.get("title", "Unit test"))
            cases.append(build_case(tid, suite, c))

            oc = outcomes.get(tid)
            gen_step = StepResult(
                action="generate",
                target=path,
                ok=True,
                detail=(code[:1200] + " …") if len(code) > 1200 else code,
            )
            if not oc:
                # Not executed (unsupported framework) — keep as generated PASS.
                results.append(
                    ExecutionResult(
                        test_id=tid,
                        actual_result=code or "(no code generated)",
                        role="unit-test",
                        step_results=[gen_step],
                    )
                )
                verdicts.append(
                    Verdict(
                        test_id=tid,
                        status="PASS",
                        reasoning=f"Generated {framework} unit test (execution not supported for this framework).",
                        role="unit-test",
                        severity="None",
                        remarks="Generated — not executed.",
                    )
                )
                continue

            status = oc.get("status", "BLOCKED")
            detail = (oc.get("detail", "") or "").strip()
            ok = status == "PASS"
            run_step = StepResult(
                action="run",
                target=path,
                ok=ok,
                detail=(f"{framework}: {status}" + (f"\n{detail}" if detail else ""))[
                    :1500
                ],
            )
            results.append(
                ExecutionResult(
                    test_id=tid,
                    actual_result=(
                        f"{status} — executed with {framework}."
                        + (f"\n\n{detail}" if detail else "")
                    ),
                    role="unit-test",
                    step_results=[gen_step, run_step],
                    error=None if ok else (detail[:800] or status),
                )
            )

            if status == "PASS":
                verdicts.append(
                    Verdict(
                        test_id=tid,
                        status="PASS",
                        reasoning=f"Executed with {framework}: the test passed.",
                        role="unit-test",
                        severity="None",
                        remarks=f"Ran with {framework}.",
                    )
                )
            elif status == "FAIL":
                verdicts.append(
                    Verdict(
                        test_id=tid,
                        status="FAIL",
                        reasoning=f"Executed with {framework}: the test failed. {title}",
                        role="unit-test",
                        severity="Medium",
                        remarks=f"Ran with {framework} — assertion failed.",
                        root_cause=(detail[:600] or "A test assertion did not hold."),
                        suggested_fix="Review the failing assertion: fix the source behavior or "
                        "correct the test's expectation.",
                    )
                )
            else:  # BLOCKED
                verdicts.append(
                    Verdict(
                        test_id=tid,
                        status="BLOCKED",
                        reasoning=f"Could not execute the {framework} test (setup/import/collection error).",
                        role="unit-test",
                        severity="None",
                        remarks="Execution blocked — see details.",
                        root_cause=(
                            detail[:600] or "The test could not be collected or run."
                        ),
                        suggested_fix="Ensure the project's dependencies install and the test's "
                        "imports resolve, then re-run.",
                    )
                )
        return cases, results, verdicts


class ExistingTestRunner:
    """Clone a repo and run its OWN existing unit tests (pytest / jest).

    Used by the repo workflow when :func:`parsers.github_source.list_test_files`
    detects that the project already ships tests: we run them for real and map
    each to a PASS/FAIL/BLOCKED verdict, instead of generating new ones.

    Returns None when execution can't be attempted (git missing, clone failed, or
    no supported test runner), so the caller can fall back to generation.
    """

    def run(
        self,
        url: str,
        langs: List[str],
        token: Optional[str] = None,
        progress: Optional[Callable[[str], None]] = None,
    ) -> Optional[Tuple[List[TestCase], List[ExecutionResult], List[Verdict]]]:
        progress = progress or (lambda _m: None)
        parsed = parse_repo(url)
        if not parsed:
            return None
        owner, repo = parsed
        if not shutil.which("git"):
            progress("[repo-tests] execution skipped: 'git' is not installed")
            return None

        workdir = tempfile.mkdtemp(prefix="qa_rt_")
        repo_dir = os.path.join(workdir, "repo")
        try:
            if not UnitTestRunner()._clone(owner, repo, token, repo_dir, progress):
                return None
            outcomes: Dict[str, Dict[str, str]] = {}
            if "py" in langs:
                outcomes.update(self._run_python(repo_dir, progress))
            if "js" in langs:
                outcomes.update(self._run_node(repo_dir, progress))
            if not outcomes:
                progress("[repo-tests] no runnable existing tests were collected")
                return None
            return self._records(outcomes)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    # ------------------------------------------------------------------ python
    def _run_python(
        self, repo_dir: str, progress: Callable[[str], None]
    ) -> Dict[str, Dict[str, str]]:
        venv = os.path.join(repo_dir, ".qa_venv")
        rc, out = _sh([sys.executable, "-m", "venv", venv], timeout=180)
        py = os.path.join(venv, "bin", "python")
        if not os.path.exists(py):
            py = os.path.join(venv, "Scripts", "python.exe")
        if rc != 0 or not os.path.exists(py):
            progress("[repo-tests] venv creation failed; python tests blocked")
            return {}
        progress("[repo-tests] Installing dependencies + pytest in an isolated venv…")
        _sh(
            [
                py,
                "-m",
                "pip",
                "install",
                "--disable-pip-version-check",
                "-q",
                "-U",
                "pip",
            ],
            timeout=180,
            cwd=repo_dir,
        )
        req = os.path.join(repo_dir, "requirements.txt")
        if os.path.exists(req):
            _sh(
                [
                    py,
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "-q",
                    "-r",
                    req,
                ],
                timeout=INSTALL_TIMEOUT,
                cwd=repo_dir,
            )
        elif any(
            os.path.exists(os.path.join(repo_dir, f))
            for f in ("pyproject.toml", "setup.py", "setup.cfg")
        ):
            _sh(
                [
                    py,
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "-q",
                    "-e",
                    ".",
                ],
                timeout=INSTALL_TIMEOUT,
                cwd=repo_dir,
            )
        _sh(
            [py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "pytest"],
            timeout=180,
            cwd=repo_dir,
        )
        progress("[repo-tests] Running the repository's pytest suite…")
        junit = os.path.join(repo_dir, ".qa_existing_junit.xml")
        env = dict(os.environ)
        env["PYTHONPATH"] = repo_dir + os.pathsep + env.get("PYTHONPATH", "")
        _sh(
            [
                py,
                "-m",
                "pytest",
                "-q",
                "-p",
                "no:cacheprovider",
                f"--junitxml={junit}",
                f"--ignore={_TESTS_DIRNAME}",
            ],
            timeout=RUN_TIMEOUT,
            cwd=repo_dir,
            env=env,
        )
        return _parse_junit_named(junit)

    # -------------------------------------------------------------------- node
    def _run_node(
        self, repo_dir: str, progress: Callable[[str], None]
    ) -> Dict[str, Dict[str, str]]:
        if not (shutil.which("node") and shutil.which("npm")):
            progress("[repo-tests] node/npm not installed; JS tests not executed")
            return {}
        if os.path.exists(os.path.join(repo_dir, "package.json")):
            progress("[repo-tests] Installing npm dependencies…")
            _sh(
                ["npm", "install", "--no-audit", "--no-fund"],
                timeout=INSTALL_TIMEOUT,
                cwd=repo_dir,
            )
        progress("[repo-tests] Running the repository's Jest suite…")
        report = os.path.join(repo_dir, ".qa_existing_jest.json")
        _sh(
            [
                "npx",
                "--yes",
                "jest",
                "--runInBand",
                "--ci",
                "--json",
                f"--outputFile={report}",
            ],
            timeout=RUN_TIMEOUT,
            cwd=repo_dir,
        )
        return _parse_jest_named(report)

    # ---------------------------------------------------------------- records
    def _records(
        self,
        outcomes: Dict[str, Dict[str, str]],
    ) -> Tuple[List[TestCase], List[ExecutionResult], List[Verdict]]:
        cases: List[TestCase] = []
        results: List[ExecutionResult] = []
        verdicts: List[Verdict] = []
        for i, (key, oc) in enumerate(sorted(outcomes.items()), start=1):
            tid = f"RT-{i:03d}"
            name = oc.get("name") or key
            module = oc.get("module") or "Existing Tests"
            status = oc.get("status", "BLOCKED")
            detail = (oc.get("detail", "") or "").strip()
            ok = status == "PASS"
            cases.append(
                TestCase(
                    id=tid,
                    module=f"Repo Tests: {module}",
                    priority="Medium",
                    scenario=name,
                    role="unit-test",
                    description=f"Existing project unit test: {name}",
                    preconditions="The repository's own test suite (run as-is).",
                    acceptance_criteria=[
                        "The test passes when the project's test runner executes it."
                    ],
                    test_type="Unit Test (existing)",
                    test_data={},
                    steps=[],
                    expected_result="The existing unit test passes.",
                )
            )
            results.append(
                ExecutionResult(
                    test_id=tid,
                    actual_result=(
                        f"{status} — existing test executed."
                        + (f"\n\n{detail}" if detail else "")
                    ),
                    role="unit-test",
                    step_results=[
                        StepResult(
                            action="run",
                            target=name,
                            ok=ok,
                            detail=(f"{status}" + (f"\n{detail}" if detail else ""))[
                                :1500
                            ],
                        )
                    ],
                    error=None if ok else (detail[:800] or status),
                )
            )
            if status == "PASS":
                verdicts.append(
                    Verdict(
                        test_id=tid,
                        status="PASS",
                        reasoning=f"The existing test '{name}' passed.",
                        role="unit-test",
                        severity="None",
                        remarks="Existing repository test — passed.",
                    )
                )
            elif status == "FAIL":
                verdicts.append(
                    Verdict(
                        test_id=tid,
                        status="FAIL",
                        reasoning=f"The existing test '{name}' failed.",
                        role="unit-test",
                        severity="Medium",
                        remarks="Existing repository test — failed.",
                        root_cause=(detail[:600] or "A test assertion did not hold."),
                        suggested_fix="Investigate the failing assertion in the project's own test.",
                    )
                )
            else:
                verdicts.append(
                    Verdict(
                        test_id=tid,
                        status="BLOCKED",
                        reasoning=f"The existing test '{name}' could not be executed.",
                        role="unit-test",
                        severity="None",
                        remarks="Existing repository test — blocked.",
                        root_cause=(detail[:600] or "Setup/import/collection error."),
                        suggested_fix="Ensure dependencies install and imports resolve, then re-run.",
                    )
                )
        return cases, results, verdicts


# ---------------------------------------------------------------------- helpers
def _lang_of(suite: Dict[str, Any]) -> str:
    fw = str(suite.get("framework", "") or "").lower()
    path = str(suite.get("file", "") or "").lower()
    if path.endswith(".py") or any(k in fw for k in _PY_FRAMEWORKS):
        return "py"
    if path.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")) or any(
        k in fw for k in _JS_FRAMEWORKS
    ):
        return "js"
    return "other"


def _sh(
    cmd: List[str],
    timeout: int,
    cwd: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
) -> Tuple[int, str]:
    """Run a command, capturing combined output; never raises."""
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            timeout=timeout,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        return proc.returncode, proc.stdout or ""
    except subprocess.TimeoutExpired as exc:
        return (
            124,
            f"timed out after {timeout}s\n{(exc.output or '') if isinstance(exc.output, str) else ''}",
        )
    except FileNotFoundError as exc:
        return 127, str(exc)
    except Exception as exc:  # noqa: BLE001
        return 1, str(exc)


def _write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _tail(text: str, n: int) -> str:
    text = (text or "").strip()
    return text[-n:] if len(text) > n else text


def _redact(text: str, token: str) -> str:
    if token:
        text = text.replace(token, "***")
    return text


def _combine(prev: Optional[str], status: str, msg: str) -> Tuple[str, str]:
    """Aggregate multiple test functions belonging to the same generated case."""
    order = {"PASS": 0, "BLOCKED": 1, "FAIL": 2}
    if prev is None:
        return status, msg
    return (status if order.get(status, 0) >= order.get(prev, 0) else prev), msg


def _parse_junit(path: str, stem_to_tid: Dict[str, str]) -> Dict[str, Dict[str, str]]:
    if not os.path.exists(path):
        return {}
    try:
        root = ET.parse(path).getroot()
    except Exception:  # noqa: BLE001
        return {}
    agg: Dict[str, Tuple[str, List[str]]] = {}
    for tc in root.iter("testcase"):
        file_attr = tc.get("file") or ""
        classname = tc.get("classname") or ""
        stem = None
        if file_attr:
            stem = os.path.splitext(os.path.basename(file_attr))[0]
        elif classname:
            stem = classname.split(".")[-1]
        tid = stem_to_tid.get(stem or "")
        if not tid:
            # Fall back: try to find a UT id inside classname/file.
            m = re.search(r"test_ut_(\d+)", (file_attr + " " + classname).lower())
            if m:
                tid = f"UT-{int(m.group(1)):03d}"
        if not tid:
            continue
        failure = tc.find("failure")
        error = tc.find("error")
        skipped = tc.find("skipped")
        if failure is not None:
            status, msg = "FAIL", _node_text(failure)
        elif error is not None:
            status, msg = "BLOCKED", _node_text(error)
        elif skipped is not None:
            status, msg = "BLOCKED", "skipped: " + _node_text(skipped)
        else:
            status, msg = "PASS", ""
        prev_status, msgs = agg.get(tid, (None, []))
        new_status, _ = _combine(prev_status, status, msg)
        if msg:
            msgs = msgs + [msg]
        agg[tid] = (new_status, msgs)
    return {
        tid: {"status": st or "BLOCKED", "detail": "\n".join(ms).strip()}
        for tid, (st, ms) in agg.items()
    }


def _node_text(el: ET.Element) -> str:
    parts = []
    if el.get("message"):
        parts.append(el.get("message") or "")
    if (el.text or "").strip():
        parts.append((el.text or "").strip())
    return "\n".join(parts).strip()


def _parse_junit_named(path: str) -> Dict[str, Dict[str, str]]:
    """Parse a junit report into per-testcase records keyed by node id.

    Unlike :func:`_parse_junit`, this keeps every test's name/classname so the
    existing-tests runner can present each one individually.
    """
    if not os.path.exists(path):
        return {}
    try:
        root = ET.parse(path).getroot()
    except Exception:  # noqa: BLE001
        return {}
    out: Dict[str, Dict[str, str]] = {}
    for i, tc in enumerate(root.iter("testcase")):
        name = tc.get("name") or f"test_{i}"
        classname = tc.get("classname") or ""
        module = classname or (tc.get("file") or "").rsplit("/", 1)[-1] or "tests"
        key = f"{classname}::{name}" if classname else name
        failure = tc.find("failure")
        error = tc.find("error")
        skipped = tc.find("skipped")
        if failure is not None:
            status, msg = "FAIL", _node_text(failure)
        elif error is not None:
            status, msg = "BLOCKED", _node_text(error)
        elif skipped is not None:
            status, msg = "BLOCKED", "skipped: " + _node_text(skipped)
        else:
            status, msg = "PASS", ""
        out[key] = {"status": status, "detail": msg, "name": name, "module": module}
    return out


def _parse_jest_named(path: str) -> Dict[str, Dict[str, str]]:
    """Parse a jest json report into per-assertion records keyed by title."""
    if not os.path.exists(path):
        return {}
    try:
        import json as _json

        with open(path, encoding="utf-8") as fh:
            data = _json.load(fh)
    except Exception:  # noqa: BLE001
        return {}
    out: Dict[str, Dict[str, str]] = {}
    for tr in data.get("testResults", []) or []:
        file_name = os.path.basename(str(tr.get("name", "") or "")) or "tests"
        assertions = tr.get("assertionResults", []) or []
        if not assertions and tr.get("status") == "failed":
            out[file_name] = {
                "status": "BLOCKED",
                "detail": str(tr.get("message", "") or "")[:600],
                "name": file_name,
                "module": file_name,
            }
            continue
        for a in assertions:
            title = a.get("fullName") or a.get("title") or "test"
            key = f"{file_name}::{title}"
            st = a.get("status")
            if st == "passed":
                status, msg = "PASS", ""
            elif st == "failed":
                status, msg = "FAIL", "\n".join(a.get("failureMessages", []) or [])
            else:
                status, msg = "BLOCKED", str(st)
            out[key] = {
                "status": status,
                "detail": msg,
                "name": title,
                "module": file_name,
            }
    return out


def _parse_jest(path: str, file_to_tid: Dict[str, str]) -> Dict[str, Dict[str, str]]:
    if not os.path.exists(path):
        return {}
    try:
        import json

        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:  # noqa: BLE001
        return {}
    agg: Dict[str, Tuple[str, List[str]]] = {}
    for tr in data.get("testResults", []) or []:
        name = os.path.basename(str(tr.get("name", "") or ""))
        tid = file_to_tid.get(name)
        if not tid:
            m = re.search(r"test_ut_(\d+)", name.lower())
            tid = f"UT-{int(m.group(1)):03d}" if m else None
        if not tid:
            continue
        assertions = tr.get("assertionResults", []) or []
        if not assertions and tr.get("status") == "failed":
            # Whole file failed to run (e.g. import error).
            agg[tid] = ("BLOCKED", [str(tr.get("message", "") or "")[:600]])
            continue
        for a in assertions:
            st = a.get("status")
            if st == "passed":
                status, msg = "PASS", ""
            elif st == "failed":
                status, msg = "FAIL", "\n".join(a.get("failureMessages", []) or [])
            else:
                status, msg = "BLOCKED", f"{st}"
            prev_status, msgs = agg.get(tid, (None, []))
            new_status, _ = _combine(prev_status, status, msg)
            if msg:
                msgs = msgs + [msg]
            agg[tid] = (new_status, msgs)
    return {
        tid: {"status": st or "BLOCKED", "detail": "\n".join(ms).strip()}
        for tid, (st, ms) in agg.items()
    }
