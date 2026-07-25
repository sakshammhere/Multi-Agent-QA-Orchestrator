"""The conductor - wires the six agents into one relay race.

Runs the pipeline per role/environment: understand/parse -> generate -> execute
(REAL Playwright by default) -> capture -> judge -> report. Every stage prints
progress. Returns a dict of everything produced.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from agents.bug_analyzer import BugAnalyzerAgent
from agents.crawler_agent import CrawlerAgent
from agents.document_agent import DocumentAgent
from agents.executor import ExecutionAgent
from agents.report_generator import ReportGeneratorAgent
from agents.result_capture import ResultCaptureAgent
from agents.test_generator import TestGeneratorAgent
from core.llm import LLM, LLMError
from parsers.document_parser import parse_document
from utils.schemas import (
    DocumentType,
    Environment,
    ExecutionResult,
    PipelineCancelled,
    Scenario,
    TestCase,
    Verdict,
)
from utils.urls import ensure_scheme


@dataclass
class PipelineConfig:
    environments: List[Environment] = field(default_factory=list)
    base_url: str = ""
    username: str = ""
    password: str = ""
    simulate: bool = False  # REAL Playwright execution by default
    headless: bool = True
    out_dir: str = "outputs"
    report_name: str = "report.xlsx"
    report_formats: List[str] = field(
        default_factory=lambda: ["xlsx", "csv", "json", "html"]
    )
    report_columns: Optional[List[str]] = None
    checks: List[str] = field(default_factory=list)  # extra: smoke | a11y | visual
    trace: bool = False  # capture a downloadable Playwright trace
    video: bool = False  # record a video of the run
    parallel: int = 1  # run test cases across N parallel browsers
    # Per-user LLM credentials. An empty value means the user has not set a key.
    openai_key: Optional[str] = ""
    openai_base_url: Optional[str] = None
    openai_provider: str = "openai"
    openai_model: str = ""
    # Per-run crawl scope for "Test a site" (None => env defaults).
    crawl_pages: Optional[int] = None
    crawl_depth: Optional[int] = None
    # Workflow 3 (spec → test-case design): which categories to generate and
    # optional JIRA push (keyed by the connected user's id).
    spec_categories: Optional[List[str]] = None
    jira_push: bool = False
    jira_uid: Optional[str] = None
    usage_callback: Optional[Callable[[Dict[str, Any]], None]] = None
    # Cooperative cancellation: a zero-arg callable returning True to abort the
    # run at the next checkpoint (between stages / test cases).
    should_cancel: Optional[Callable[[], bool]] = None


class QAPipeline:
    def __init__(
        self, config: PipelineConfig, progress: Optional[Callable[[str], None]] = None
    ) -> None:
        self.config = config
        self.progress = progress or (lambda msg: print(msg))
        self.llm = LLM(
            api_key=config.openai_key,
            base_url=config.openai_base_url,
            provider=config.openai_provider,
            model=config.openai_model,
            usage_callback=config.usage_callback,
        )
        self.document_agent = DocumentAgent(self.llm)
        self.generator = TestGeneratorAgent(self.llm)
        self.crawler = CrawlerAgent(
            simulate=config.simulate,
            max_pages=config.crawl_pages,
            max_depth=config.crawl_depth,
        )
        self.executor = ExecutionAgent(
            simulate=config.simulate,
            screenshot_dir=f"{config.out_dir}/screenshots",
            headless=config.headless,
            trace=config.trace,
            video=config.video,
            parallel=config.parallel,
            artifact_dir=f"{config.out_dir}/reports",
            should_cancel=config.should_cancel,
        )
        self.capture = ResultCaptureAgent(log_dir=f"{config.out_dir}/logs")
        self.analyzer = BugAnalyzerAgent(self.llm)
        self.reporter = ReportGeneratorAgent(out_dir=f"{config.out_dir}/reports")

    def _ck(self) -> None:
        """Cancellation checkpoint: abort promptly when the user cancels."""
        if self.config.should_cancel and self.config.should_cancel():
            raise PipelineCancelled()

    def _environments(self) -> List[Environment]:
        if self.config.environments:
            return self.config.environments
        return [
            Environment(
                name="default",
                role="user",
                base_url=self.config.base_url,
                username=self.config.username,
                password=self.config.password,
            )
        ]

    def run(
        self,
        plan_text: Optional[str] = None,
        document_path: Optional[str] = None,
        github_url: Optional[str] = None,
        github_token: Optional[str] = None,
        cases: Optional[List[Dict[str, Any]]] = None,
        workflow: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not self.llm.configured:
            raise LLMError(
                "No OpenAI API key is set for your account. Add your key in "
                "Settings → OpenAI API key, then run again."
            )
        # Workflow 3: design a comprehensive test-case suite from a spec (no
        # browser execution). Handled entirely by its own branch.
        if workflow == "spec":
            return self._run_spec(plan_text=plan_text, document_path=document_path)
        chain = " -> ".join(self.llm.models)
        self.progress(
            f"[brain] LLM models = {chain}; execution = {'simulate' if self.config.simulate else 'REAL Playwright'}"
        )
        self._ck()

        finished_cases: Optional[List[Dict[str, Any]]] = None
        base_scenarios: Optional[List[Scenario]] = None
        all_cases: List[TestCase] = []
        all_results: List[ExecutionResult] = []
        all_verdicts: List[Verdict] = []

        environments = self._environments()
        # GitHub with NO environment URL => review the repository's code instead
        # of driving a browser against a live site.
        review_mode = bool(github_url) and not any(
            (e.base_url or "").strip() for e in environments
        )

        # Re-run of specific, already-generated cases: execute them directly and
        # skip intake + generation entirely (a fast, deterministic re-run).
        if cases:
            all_cases, all_results, all_verdicts = self._run_selected_cases(
                cases, environments
            )
        elif review_mode:
            from agents.code_reviewer import CodeReviewAgent

            self.progress(
                "[1/3] Code review mode — no environment URL; reviewing the repository source"
            )
            self._ck()
            all_cases, all_results, all_verdicts = CodeReviewAgent(self.llm).review(
                github_url,
                token=github_token,
                progress=self.progress,
            )
            self._ck()
            # In addition to the review, generate a comprehensive unit-test suite
            # for the repository (opt-out via QA_GITHUB_UNIT_TESTS=false) and, by
            # default, EXECUTE it against a clone so the report shows real
            # pass/fail (opt-out via QA_GITHUB_UNIT_TEST_EXEC=false).
            if os.environ.get("QA_GITHUB_UNIT_TESTS", "true").lower() not in (
                "0",
                "false",
                "no",
            ):
                try:
                    uc, ur, uv = self._repo_unit_tests(github_url, github_token)
                    all_cases += uc
                    all_results += ur
                    all_verdicts += uv
                except LLMError:
                    raise
                except (
                    Exception
                ) as exc:  # noqa: BLE001 - unit-test step must not kill the review
                    self.progress(f"[unit-tests] skipped: {exc}")
        else:
            # --- [1/6] Intake / Document Understanding ---
            if github_url and not plan_text and not document_path:
                from parsers.github_source import fetch_repo_plan

                plan_text = fetch_repo_plan(github_url, token=github_token)
                self.progress(f"[1/6] Intake: understood GitHub repo {github_url}")
            if document_path:
                parsed = parse_document(document_path)
                self.progress(
                    f"[1/6] Intake: parsed '{parsed.source}' -> {parsed.doc_type.value}"
                )
                if parsed.doc_type == DocumentType.TEST_CASES:
                    finished_cases = parsed.test_cases
                else:
                    plan_text = parsed.text
            if finished_cases is None and plan_text:
                base_scenarios = self.document_agent.run(plan_text)
                self.progress(
                    f"[1/6] Understanding: {len(base_scenarios)} scenarios extracted"
                )
            elif finished_cases is not None:
                self.progress(
                    f"[1/6] Using {len(finished_cases)} finished test cases from document"
                )
            else:
                self.progress(
                    "[1/6] Generate mode: will crawl each site to derive scenarios"
                )

            for (
                env
            ) in environments:  # guarantee a scheme so navigation never gets BLOCKED
                env.base_url = ensure_scheme(env.base_url)

            checks = [c.lower() for c in (self.config.checks or [])]
            for env in environments:
                self._ck()
                label = f"{env.name}/{env.role}"
                crawl = None
                # --- [2/6] Test case generation (per role) ---
                if finished_cases is not None:
                    cases = self.generator.from_dicts(finished_cases, role=env.role)
                elif base_scenarios is not None:
                    # Ground selectors in the real DOM when we can afford a crawl.
                    if env.base_url and checks:
                        crawl = self.crawler.run(env)
                    cases = self.generator.run(
                        base_scenarios, env.base_url, env.role, crawl=crawl
                    )
                else:
                    crawl = self.crawler.run(env)
                    scen = self.document_agent.scenarios_from_crawl(crawl, env.role)
                    cases = self.generator.run(
                        scen, env.base_url, env.role, crawl=crawl
                    )
                cases += self.generator.access_matrix_cases(
                    environments, env.role, env.base_url
                )
                self.progress(f"[2/6] {label}: {len(cases)} test cases generated")
                self._ck()

                # --- [3/6] Execution ---
                results = self.executor.run_all(cases, env)
                self.progress(f"[3/6] {label}: executed {len(results)} tests")

                # --- [4/6] Result capture ---
                log_path = self.capture.capture(results, env.role)
                self.progress(f"[4/6] {label}: results logged -> {log_path}")

                # --- [5/6] Bug analysis (LLM-as-judge) ---
                self._ck()
                verdicts = self.analyzer.analyze(cases, results)
                passed = sum(1 for v in verdicts if v.status == "PASS")
                self.progress(f"[5/6] {label}: {passed}/{len(verdicts)} passed")

                all_cases += cases
                all_results += results
                all_verdicts += verdicts

                # --- Extra checks (smoke / a11y / visual) — deterministic, self-judged ---
                if checks and env.base_url and not self.config.simulate:
                    if crawl is None:
                        crawl = self.crawler.run(env)
                    ec, er, ev = self._extra_checks(checks, crawl, env, label)
                    all_cases += ec
                    all_results += er
                    all_verdicts += ev

        # --- [6/6] Report (multiple formats) ---
        import time as _time

        report_meta = {
            "generated_at": _time.time(),
            "mode": (
                "github"
                if github_url
                else (
                    "document" if document_path else "plan" if plan_text else "generate"
                )
            ),
            "simulate": self.config.simulate,
            "llm_mode": self.llm.mode,
            "environments": [
                f"{e.name}/{e.role}"
                + (f" ({e.base_url})" if (e.base_url or "").strip() else "")
                for e in environments
            ],
        }
        report_path = self.reporter.generate(
            all_cases,
            all_results,
            all_verdicts,
            filename=self.config.report_name,
            formats=self.config.report_formats,
            columns=self.config.report_columns,
            meta=report_meta,
        )
        report_paths = [
            os.path.splitext(report_path)[0] + "." + f
            for f in self.config.report_formats
        ]
        report_paths = [p for p in report_paths if os.path.exists(p)]

        # Bundle screenshots into a single downloadable ZIP (no loose PNGs on disk).
        screenshots_zip = self._write_screenshots_zip(report_path, all_results)

        # Rename executor trace/video artifacts to match the report stem so the
        # download endpoints can resolve them by job id.
        exec_artifacts = self._collect_exec_artifacts(report_path)

        total_pass = sum(1 for v in all_verdicts if v.status == "PASS")
        self.progress(
            f"[6/6] Report written -> {report_path} "
            f"(+{len(report_paths) - 1} other formats) ({total_pass}/{len(all_verdicts)} passed overall)"
        )

        return {
            "scenarios": base_scenarios or [],
            "cases": all_cases,
            "results": all_results,
            "verdicts": all_verdicts,
            "report_path": report_path,
            "report_paths": report_paths,
            "screenshots_zip": screenshots_zip,
            "extra_artifacts": exec_artifacts,
            "llm_mode": self.llm.mode,
            "passed": total_pass,
            "total": len(all_verdicts),
        }

    # ---------------------------------------------------- repo unit tests (wf 2)
    def _repo_unit_tests(self, github_url, github_token):
        """Prefer running the repo's EXISTING tests; else generate + execute.

        Returns (cases, results, verdicts). Never raises for non-LLM errors —
        degrades to generated-only records so the review still completes.
        """
        from agents.unit_test_generator import UnitTestAgent, records_generated
        from agents.unit_test_runner import (
            ExistingTestRunner,
            UnitTestRunner,
            execution_enabled,
        )
        from parsers.github_source import list_test_files

        # 1) Does the repository already ship unit tests?
        detected = {"has_tests": False, "langs": []}
        try:
            detected = list_test_files(github_url, token=github_token)
        except Exception as exc:  # noqa: BLE001
            self.progress(f"[unit-tests] test detection failed: {exc}")

        if detected.get("has_tests") and execution_enabled():
            self._ck()
            self.progress(
                f"[unit-tests] Detected {len(detected.get('files', []))} existing test file(s) "
                f"({', '.join(detected.get('langs', [])) or 'unknown'}) — running them"
            )
            try:
                records = ExistingTestRunner().run(
                    github_url,
                    detected.get("langs", []),
                    token=github_token,
                    progress=self.progress,
                )
            except Exception as exc:  # noqa: BLE001
                self.progress(f"[unit-tests] existing-test run failed: {exc}")
                records = None
            if records and records[0]:
                return records
            self.progress(
                "[unit-tests] existing tests could not be run — generating a suite instead"
            )
        else:
            self.progress(
                "[unit-tests] No existing tests found — generating a unit-test suite"
            )

        # 2) Generate a suite, then execute it (opt-out via env).
        self._ck()
        suites = UnitTestAgent(self.llm).generate_suites(
            github_url,
            token=github_token,
            progress=self.progress,
        )
        records = None
        if suites and execution_enabled():
            try:
                records = UnitTestRunner().run(
                    github_url,
                    suites,
                    token=github_token,
                    progress=self.progress,
                )
            except Exception as exc:  # noqa: BLE001 - fall back to generated-only
                self.progress(
                    f"[unit-tests] execution failed, keeping generated tests: {exc}"
                )
                records = None
        if records is None:
            records = records_generated(suites)
        return records

    # -------------------------------------------------------- spec design (wf 3)
    def _run_spec(self, plan_text=None, document_path=None) -> Dict[str, Any]:
        """Workflow 3: BRD/FSD/TSD → comprehensive designed test cases → report.

        No browser execution. Exports CSV/XLSX/JSON/HTML and, when a JIRA
        connection is configured for the user, creates each case as an issue.
        """
        import time as _time

        from agents.spec_report import SpecReportWriter
        from agents.spec_test_designer import SpecTestDesigner, summarize_by_category

        self._ck()
        source = "specification"
        spec_text = plan_text or ""
        if document_path:
            parsed = parse_document(document_path)
            spec_text = parsed.text or spec_text
            source = parsed.source or "specification"
            self.progress(f"[1/3] Intake: parsed '{source}' for test-case design")
        else:
            self.progress("[1/3] Intake: using the pasted specification text")
        if not (spec_text or "").strip():
            raise LLMError("No specification text found to design test cases from.")

        self._ck()
        rows = SpecTestDesigner(self.llm).design(
            spec_text,
            categories=self.config.spec_categories,
            progress=self.progress,
        )
        if not rows:
            raise LLMError(
                "No test cases could be designed from this document. "
                "Make sure it describes features/requirements to test."
            )
        self.progress(f"[2/3] Designed {len(rows)} test case(s)")

        # Optional JIRA push.
        jira_summary = ""
        if self.config.jira_push and self.config.jira_uid:
            self._ck()
            try:
                from backend.services import jira_svc

                res = jira_svc.create_test_cases(
                    self.config.jira_uid,
                    rows,
                    progress=self.progress,
                )
                if res.get("created") or res.get("epics"):
                    epics = res.get("epics") or 0
                    epic_part = f"{epics} epic(s) + " if epics else ""
                    jira_summary = (
                        f"Created {epic_part}{res.get('created', 0)} test case(s) in "
                        f"{res.get('project_key', 'JIRA')}"
                        + (f", {res['failed']} failed" if res.get("failed") else "")
                    )
                elif res.get("error"):
                    jira_summary = f"JIRA push failed: {res['error']}"
                    self.progress(f"[jira] {res['error']}")
            except Exception as exc:  # noqa: BLE001 - JIRA must not kill the export
                self.progress(f"[jira] push skipped: {exc}")
                jira_summary = f"JIRA push skipped: {exc}"

        # Report (design document).
        self._ck()
        meta = {
            "generated_at": _time.time(),
            "source": source,
            "mode": "spec",
            "jira": jira_summary,
            "categories": summarize_by_category(rows),
        }
        written = SpecReportWriter(out_dir=f"{self.config.out_dir}/reports").generate(
            rows,
            filename=self.config.report_name,
            formats=self.config.report_formats,
            meta=meta,
        )
        report_path = None
        for pref in ("xlsx", "csv"):
            for p in written:
                if p.endswith("." + pref):
                    report_path = p
                    break
            if report_path:
                break
        report_path = report_path or (written[0] if written else "")
        self.progress(
            f"[3/3] Test-case document written -> {report_path} "
            f"(+{max(0, len(written) - 1)} other formats)"
        )

        return {
            "scenarios": [],
            "cases": [],
            "results": [],
            "verdicts": [],
            "report_path": report_path,
            "report_paths": written,
            "screenshots_zip": None,
            "extra_artifacts": [],
            "llm_mode": self.llm.mode,
            "passed": len(rows),
            "total": len(rows),
            "spec_rows": rows,
            "jira_summary": jira_summary,
        }

    # -------------------------------------------------------- re-run selected
    def _run_selected_cases(self, case_dicts, environments):
        """Execute a specific set of previously-generated cases (a re-run).

        Only browser-executable cases (those with steps) are runnable; step-less
        artifacts like code-review findings are skipped with a note.
        """
        runnable = [c for c in (case_dicts or []) if (c.get("steps") or [])]
        skipped = len(case_dicts or []) - len(runnable)
        self.progress(
            f"[1/3] Re-run: executing {len(runnable)} selected test case(s)"
            + (f" ({skipped} non-executable skipped)" if skipped else "")
        )
        all_cases, all_results, all_verdicts = [], [], []
        for env in environments:
            self._ck()
            env.base_url = ensure_scheme(env.base_url)
            label = f"{env.name}/{env.role}"
            # Preserve each case's original role rather than overriding it.
            cases = self.generator.from_dicts(runnable, role=None)
            for c, raw in zip(cases, runnable):
                if not c.role and raw.get("role"):
                    c.role = raw.get("role")
            self.progress(f"[2/3] {label}: running {len(cases)} case(s)")
            results = self.executor.run_all(cases, env)
            self.capture.capture(results, env.role)
            verdicts = self.analyzer.analyze(cases, results)
            passed = sum(1 for v in verdicts if v.status == "PASS")
            self.progress(f"[3/3] {label}: {passed}/{len(verdicts)} passed")
            all_cases += cases
            all_results += results
            all_verdicts += verdicts
        return all_cases, all_results, all_verdicts

    # ------------------------------------------------------------ extra checks
    def _extra_checks(self, checks, crawl, env, label):
        cases, results, verdicts = [], [], []
        if "visual" in checks:
            from agents.visual_agent import VisualAgent

            self.progress(
                f"[+] {label}: visual regression on {len(getattr(crawl, 'pages', []) or [])} page(s)"
            )
            c, r, v = VisualAgent(headless=self.config.headless).run(crawl, env)
            cases += c
            results += r
            verdicts += v
        if "smoke" in checks:
            from agents.smoke_agent import SmokeAgent

            self.progress(
                f"[+] {label}: smoke sweep on {len(getattr(crawl, 'pages', []) or [])} page(s)"
            )
            c, r, v = SmokeAgent(headless=self.config.headless).run(crawl, env)
            cases += c
            results += r
            verdicts += v
        if "a11y" in checks:
            from agents.a11y_agent import A11yAgent

            self.progress(f"[+] {label}: accessibility audit")
            c, r, v = A11yAgent(headless=self.config.headless).run(crawl, env)
            cases += c
            results += r
            verdicts += v
        return cases, results, verdicts

    def _collect_exec_artifacts(self, report_path: str) -> List[str]:
        """Move any executor trace/video files next to the report, keyed by stem."""
        import shutil

        stem = os.path.splitext(report_path)[0]
        collected: List[str] = []
        for kind, src in getattr(self.executor, "artifacts", []):
            if not src or not os.path.exists(src):
                continue
            ext = os.path.splitext(src)[1] or (".zip" if kind == "trace" else ".webm")
            dest = f"{stem}_{kind}{ext}"
            try:
                shutil.move(src, dest)
                collected.append(dest)
            except Exception:  # noqa: BLE001
                collected.append(src)
        return collected

    @staticmethod
    def _write_screenshots_zip(
        report_path: str, results: List[ExecutionResult]
    ) -> Optional[str]:
        import base64
        import zipfile

        shots = [
            (r, r.screenshot_b64) for r in results if getattr(r, "screenshot_b64", None)
        ]
        if not shots:
            return None
        zip_path = os.path.splitext(report_path)[0] + "_screenshots.zip"
        try:
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                for r, b64 in shots:
                    name = r.screenshot or f"{r.test_id}.png"
                    if r.role:
                        name = f"{r.role}/{name}"
                    zf.writestr(name, base64.b64decode(b64))
            return zip_path
        except Exception:  # noqa: BLE001
            return None
