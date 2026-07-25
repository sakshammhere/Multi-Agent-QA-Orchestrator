"""In-memory job manager + persistent run history.

Runs the QA pipeline in a background thread (Playwright's sync API needs a
thread without a running asyncio loop) and tracks per-job status/progress so the
UI can poll. Each run writes a uniquely-named report and appends a metadata
record to a history file, so the Reports page can list every past run (time,
environments/credentials used, formats produced, pass/total) and re-download it.

Passwords are NEVER stored in history - only the username/role/URL are kept.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from backend.services import supabase_auth as sb
from backend.services import supabase_storage as storage
from core.pipeline import PipelineConfig, QAPipeline
from utils.schemas import Environment, PipelineCancelled, to_dict

# Output location is configurable so it can live outside a synced folder
# (e.g. OneDrive/Dropbox), which can silently strip write permissions.
OUT_DIR = os.environ.get("QA_OUTPUT_DIR", "outputs")
HISTORY_PATH = os.environ.get("QA_HISTORY_PATH", os.path.join(OUT_DIR, "history.json"))
REPORTS_DIR = os.path.join(OUT_DIR, "reports")
# Per-job "run spec" sidecars capture the full run configuration + test cases so a
# run can be re-run in full or for just its failed cases (passwords never stored).
RUNSPEC_DIR = os.path.join(OUT_DIR, "runspecs")

# Human-friendly, JIRA-style run identifiers (QA-RUN-0001, QA-RUN-0002, …).
RUN_ID_PREFIX = "QA-RUN-"
_COUNTER_PATH = os.environ.get(
    "QA_RUN_COUNTER_PATH", os.path.join(OUT_DIR, "run_counter.json")
)
_counter_lock = threading.Lock()
_run_counter: Optional[int] = None


def _seed_run_counter() -> int:
    """Highest run number seen so far — from the counter file and any QA-RUN-N
    already in local history — so ids never collide across restarts."""
    start = 0
    try:
        with open(_COUNTER_PATH, "r", encoding="utf-8") as fh:
            start = int(json.load(fh).get("last", 0))
    except Exception:  # noqa: BLE001
        pass
    try:
        if os.path.exists(HISTORY_PATH):
            with open(HISTORY_PATH, "r", encoding="utf-8") as fh:
                rows = json.load(fh)
            for r in rows if isinstance(rows, list) else []:
                m = re.match(r"QA-RUN-0*(\d+)$", str(r.get("job_id", "")))
                if m:
                    start = max(start, int(m.group(1)))
    except Exception:  # noqa: BLE001
        pass
    return start


def _next_run_id() -> str:
    """A sequential, readable run id, e.g. QA-RUN-0007 (JIRA-style)."""
    global _run_counter
    with _counter_lock:
        if _run_counter is None:
            _run_counter = _seed_run_counter()
        _run_counter += 1
        try:
            os.makedirs(os.path.dirname(_COUNTER_PATH) or ".", exist_ok=True)
            with open(_COUNTER_PATH, "w", encoding="utf-8") as fh:
                json.dump({"last": _run_counter}, fh)
        except Exception:  # noqa: BLE001
            pass
        return f"{RUN_ID_PREFIX}{_run_counter:04d}"


def _default_run_name(
    *,
    workflow: Optional[str],
    mode: str,
    github_url: Optional[str] = None,
    document_path: Optional[str] = None,
    environments: Optional[List[Any]] = None,
) -> str:
    """Derive a readable run label when the user didn't supply one (e.g. voice runs)."""

    def _basename(p: str) -> str:
        return os.path.basename((p or "").rstrip("/\\")) or (p or "")

    if workflow == "spec" or mode == "spec":
        return (
            f"Spec design · {_basename(document_path)}"
            if document_path
            else "Spec test design"
        )
    if github_url:
        slug = github_url.rstrip("/").split("github.com/")[-1].strip("/")
        return f"Repo QA · {slug or github_url}"
    if document_path:
        return f"Test plan · {_basename(document_path)}"
    for env in environments or []:
        url = getattr(env, "base_url", "") or ""
        if url:
            host = url.split("://")[-1].split("/")[0]
            return f"Site test · {host}"
    if mode == "plan":
        return "Pasted test plan"
    return "Functional run"


def _runspec_path(job_id: str) -> str:
    return os.path.join(RUNSPEC_DIR, f"{job_id}.json")


def _write_runspec(spec: Dict[str, Any]) -> None:
    """Persist a run spec sidecar (best-effort; never breaks a run)."""
    try:
        os.makedirs(RUNSPEC_DIR, exist_ok=True)
        with open(_runspec_path(spec.get("job_id", "")), "w", encoding="utf-8") as fh:
            json.dump(spec, fh)
    except Exception as exc:  # noqa: BLE001
        print(f"[runspec] failed to write for {spec.get('job_id')}: {exc}")


def read_runspec(
    job_id: str, owner_id: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Load a run spec by id, scoped to the owner when known."""
    path = _runspec_path(job_id)
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as fh:
            spec = json.load(fh)
    except Exception:  # noqa: BLE001
        return None
    if owner_id is not None and spec.get("owner_id") not in (None, owner_id):
        return None
    return spec


_CONTENT_TYPES = {
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".csv": "text/csv",
    ".json": "application/json",
    ".html": "text/html",
    ".zip": "application/zip",
}


def _content_type(path: str) -> str:
    return _CONTENT_TYPES.get(
        os.path.splitext(path)[1].lower(), "application/octet-stream"
    )


def _persist_artifacts(
    user_token: Optional[str],
    job_id: str,
    paths: List[str],
    progress: Optional[Callable[[str], None]] = None,
) -> None:
    """Best-effort upload of run artifacts to Supabase Storage (per-user).

    Keeps past runs downloadable across server restarts / machines. A no-op when
    Supabase Storage isn't configured or the user isn't signed in. Upload
    outcomes are logged (and surfaced in job progress) so a misconfigured bucket
    is easy to spot instead of silently losing downloads.
    """

    def log(msg: str) -> None:
        print(f"[storage] {msg}")
        if progress:
            progress(f"[storage] {msg}")

    if not storage.configured():
        return
    if not user_token:
        log("skipped upload: no user token (sign in with Supabase to persist reports)")
        return
    user = sb.get_user(user_token) if sb.configured() else None
    uid = (user or {}).get("id")
    if not uid:
        log("skipped upload: could not resolve user id from token")
        return
    ok, fail = 0, 0
    for path in paths:
        if not path or not os.path.exists(path):
            continue
        if storage.upload_file(
            user_token,
            storage.object_path(uid, job_id, os.path.basename(path)),
            path,
            _content_type(path),
        ):
            ok += 1
        else:
            fail += 1
    if ok:
        log(f"uploaded {ok} file(s) to bucket for this run")
    if fail:
        log(
            f"{fail} file(s) FAILED to upload — check the '{storage.BUCKET}' bucket exists and its RLS policy"
        )


@dataclass
class Job:
    id: str
    name: Optional[str] = None  # optional human label; auto-derived if omitted
    status: str = "pending"  # pending | running | done | error | cancelled
    progress: List[str] = field(default_factory=list)
    # Epoch timestamp for each progress line (same index). Powers the GitHub
    # Actions–style live run view (per-step durations + relative times).
    progress_ts: List[float] = field(default_factory=list)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    report_path: Optional[str] = None
    summary: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None
    token_usage: List[Dict[str, Any]] = field(default_factory=list)
    owner_id: Optional[str] = None
    # Set when the user requests cancellation; the pipeline checks it and aborts.
    cancel_event: threading.Event = field(default_factory=threading.Event)


def _append_history(record: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(HISTORY_PATH) or ".", exist_ok=True)
    history: List[Dict[str, Any]] = []
    if os.path.exists(HISTORY_PATH):
        try:
            with open(HISTORY_PATH, "r", encoding="utf-8") as fh:
                history = json.load(fh)
        except Exception:  # noqa: BLE001
            history = []
    history.append(record)
    with open(HISTORY_PATH, "w", encoding="utf-8") as fh:
        json.dump(history, fh, indent=2)


_SB_COLUMNS = (
    "job_id",
    "run_name",
    "mode",
    "simulate",
    "headless",
    "environments",
    "formats",
    "has_screenshots",
    "passed",
    "total",
    "llm_mode",
    "token_total",
    "token_usage",
)


def _record_history(record: Dict[str, Any], user_token: Optional[str]) -> None:
    """Persist a run: per-user in Supabase when configured, else local file."""

    if sb.configured() and user_token:
        payload = {k: record[k] for k in _SB_COLUMNS if k in record}
        if sb.insert_run(user_token, payload):
            return  # stored in Supabase; skip the shared local file
    _append_history(record)


def read_history(owner_id: Optional[str] = None) -> List[Dict[str, Any]]:
    if not os.path.exists(HISTORY_PATH):
        return []
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        rows = data if isinstance(data, list) else []
        if owner_id:
            rows = [r for r in rows if r.get("owner_id") == owner_id]
        return sorted(rows, key=lambda r: r.get("created_at", 0), reverse=True)
    except Exception:  # noqa: BLE001
        return []


def summarize_run_comparison(
    left: Dict[str, Any], right: Dict[str, Any]
) -> Dict[str, Any]:
    """Summarize two historical runs for a lightweight comparison view."""

    def _snapshot(run: Dict[str, Any]) -> Dict[str, Any]:
        verdicts = run.get("verdicts_min") or []
        counts = {"PASS": 0, "FAIL": 0, "BLOCKED": 0}
        for verdict in verdicts:
            st = (verdict.get("status") or "").upper()
            if st in counts:
                counts[st] += 1
        total = int(run.get("total") or 0) or max(sum(counts.values()), 1)
        passed = int(run.get("passed") or 0) or counts["PASS"]
        failed = counts["FAIL"]
        blocked = counts["BLOCKED"]
        rate = round(100 * (passed / total), 1) if total else 0.0
        duration = None
        if run.get("finished_at") and run.get("created_at"):
            duration = round(
                max(float(run["finished_at"]) - float(run["created_at"]), 0), 1
            )
        return {
            "job_id": run.get("job_id"),
            "pass_rate": rate,
            "passed": passed,
            "failed": failed,
            "blocked": blocked,
            "total": total,
            "tokens": int(run.get("token_total") or 0),
            "duration": duration,
        }

    left_s = _snapshot(left)
    right_s = _snapshot(right)
    delta = {
        "pass_rate": round(right_s["pass_rate"] - left_s["pass_rate"], 1),
        "passed": right_s["passed"] - left_s["passed"],
        "failed": max(right_s["failed"] - left_s["failed"], 0),
        "blocked": max(right_s["blocked"] - left_s["blocked"], 0),
        "tokens": right_s["tokens"] - left_s["tokens"],
        "duration": round((right_s["duration"] or 0) - (left_s["duration"] or 0), 1),
    }
    trend = (
        "better"
        if delta["pass_rate"] > 0
        else "worse" if delta["pass_rate"] < 0 else "same"
    )
    return {"left": left_s, "right": right_s, "delta": delta, "trend": trend}


class JobManager:
    def __init__(self) -> None:
        self._jobs: Dict[str, Job] = {}
        self._lock = threading.Lock()

    def get(self, job_id: str) -> Optional[Job]:
        return self._jobs.get(job_id)

    def cancel(self, job_id: str, owner_id: Optional[str] = None) -> str:
        """Request cancellation of a running job.

        Returns one of: 'unknown' (no such job), 'forbidden' (not the owner),
        'not_running' (already finished), or 'cancelling' (signal sent).
        """
        job = self._jobs.get(job_id)
        if not job:
            return "unknown"
        if owner_id is not None and job.owner_id not in (None, owner_id):
            return "forbidden"
        if job.status not in ("pending", "running"):
            return "not_running"
        job.cancel_event.set()
        # Surface intent immediately in the live log; the worker flips the final
        # status to 'cancelled' once the pipeline reaches its next checkpoint.
        job.progress.append(
            "[cancelled] Cancellation requested — stopping after the current step…"
        )
        job.progress_ts.append(time.time())
        return "cancelling"

    def start(
        self,
        environments: List[Environment],
        plan_text: Optional[str],
        document_path: Optional[str],
        simulate: bool,
        headless: bool = True,
        out_dir: str = OUT_DIR,
        github_url: Optional[str] = None,
        report_formats: Optional[List[str]] = None,
        report_columns: Optional[List[str]] = None,
        user_token: Optional[str] = None,
        owner_id: Optional[str] = None,
        run_name: Optional[str] = None,
        github_token: Optional[str] = None,
        checks: Optional[List[str]] = None,
        trace: bool = False,
        video: bool = False,
        parallel: int = 1,
        openai_key: Optional[str] = None,
        openai_base_url: Optional[str] = None,
        openai_provider: str = "openai",
        openai_model: str = "",
        crawl_pages: Optional[int] = None,
        crawl_depth: Optional[int] = None,
        cases: Optional[List[Dict[str, Any]]] = None,
        workflow: Optional[str] = None,
        spec_categories: Optional[List[str]] = None,
        jira_push: bool = False,
        jira_uid: Optional[str] = None,
    ) -> str:
        job_id = _next_run_id()
        job = Job(id=job_id, status="pending", owner_id=owner_id)
        with self._lock:
            self._jobs[job_id] = job

        if workflow == "spec":
            mode = "spec"
        else:
            mode = (
                "github"
                if github_url
                else (
                    "document" if document_path else "plan" if plan_text else "generate"
                )
            )
        # Every run gets a readable label. Voice/unnamed runs fall back to a
        # sensible default derived from the workflow + target.
        run_name = (run_name or "").strip() or _default_run_name(
            workflow=workflow,
            mode=mode,
            github_url=github_url,
            document_path=document_path,
            environments=environments,
        )
        job.name = run_name
        # A re-run of specific cases executes them directly (no generation).
        rerun_only = bool(cases)
        created_at = time.time()
        # Credentials snapshot WITHOUT passwords.
        env_meta = [
            {
                "name": e.name,
                "role": e.role,
                "base_url": e.base_url,
                "username": e.username,
            }
            for e in environments
        ]

        def worker() -> None:
            job.status = "running"
            job.started_at = time.time()

            def progress(msg: str) -> None:
                job.progress.append(msg)
                job.progress_ts.append(time.time())

            def record_usage(event: Dict[str, Any]) -> None:
                job.token_usage.append(event)

            try:
                config = PipelineConfig(
                    environments=environments,
                    simulate=simulate,
                    headless=headless,
                    out_dir=out_dir,
                    report_name=f"report_{job_id}.xlsx",
                    report_formats=report_formats or ["xlsx", "csv", "json", "html"],
                    report_columns=report_columns,
                    checks=checks or [],
                    trace=trace,
                    video=video,
                    parallel=parallel,
                    openai_key=openai_key,
                    openai_base_url=openai_base_url,
                    openai_provider=openai_provider,
                    openai_model=openai_model,
                    crawl_pages=crawl_pages,
                    crawl_depth=crawl_depth,
                    spec_categories=spec_categories,
                    jira_push=jira_push,
                    jira_uid=jira_uid,
                    usage_callback=record_usage,
                    should_cancel=job.cancel_event.is_set,
                )
                result = QAPipeline(config, progress=progress).run(
                    plan_text=plan_text,
                    document_path=document_path,
                    github_url=github_url,
                    github_token=github_token,
                    cases=cases,
                    workflow=workflow,
                )
                job.report_path = result["report_path"]
                formats = [
                    os.path.splitext(os.path.basename(p))[1].lstrip(".")
                    for p in result.get("report_paths", [])
                ]
                has_shots = bool(result.get("screenshots_zip"))
                job.summary = {
                    "run_name": run_name,
                    "llm_mode": result["llm_mode"],
                    "passed": result["passed"],
                    "total": result["total"],
                    "report_formats": formats,
                    "has_screenshots": has_shots,
                    "verdicts": to_dict(result["verdicts"]),
                    "cases": to_dict(result["cases"]),
                    "results": to_dict(result["results"]),
                    "token_usage": list(job.token_usage),
                }
                if result.get("spec_rows") is not None:
                    job.summary["spec_rows"] = result.get("spec_rows")
                    job.summary["jira_summary"] = result.get("jira_summary", "")
                    job.summary["workflow"] = "spec"
                job.status = "done"
                job.finished_at = time.time()
                artifacts = list(result.get("report_paths", []))
                if result.get("screenshots_zip"):
                    artifacts.append(result["screenshots_zip"])
                artifacts += list(result.get("extra_artifacts", []))
                _persist_artifacts(user_token, job_id, artifacts, progress)
                # Compact per-test snapshot powers the Trends page + flaky detection.
                verdict_min = [
                    {
                        "id": v.get("test_id"),
                        "status": v.get("status"),
                        "severity": v.get("severity"),
                        "role": v.get("role"),
                    }
                    for v in job.summary.get("verdicts", [])
                    if v.get("test_id")
                ]
                record = {
                    "job_id": job_id,
                    "run_name": run_name,
                    "created_at": created_at,
                    "finished_at": time.time(),
                    "owner_id": owner_id,
                    "workflow": workflow or "functional",
                    # True when this run actually created test cases in JIRA.
                    "jira": bool(
                        (result.get("jira_summary") or "")
                        .strip()
                        .lower()
                        .startswith("created")
                    ),
                    "mode": mode,
                    "simulate": simulate,
                    "headless": headless,
                    "environments": env_meta,
                    "formats": formats,
                    "has_screenshots": has_shots,
                    "passed": result["passed"],
                    "total": result["total"],
                    "llm_mode": result["llm_mode"],
                    "verdicts_min": verdict_min,
                    "token_total": sum(
                        int(event.get("total_tokens", 0) or 0)
                        for event in job.token_usage
                    ),
                    "token_usage": list(job.token_usage),
                }
                _record_history(record, user_token)

                # Persist a run spec so this run can be re-run in full or for
                # only its failed cases. Passwords are intentionally excluded.
                failed_ids = [
                    v["id"]
                    for v in verdict_min
                    if v.get("status") in ("FAIL", "BLOCKED") and v.get("id")
                ]
                _write_runspec(
                    {
                        "job_id": job_id,
                        "run_name": run_name,
                        "created_at": created_at,
                        "owner_id": owner_id,
                        "mode": mode,
                        "rerun_only": rerun_only,
                        "config": {
                            "workflow": workflow or "functional",
                            "run_name": run_name,
                            "spec_categories": spec_categories,
                            "mode": mode,
                            "plan_text": plan_text,
                            "document_path": document_path,
                            "github_url": github_url,
                            "simulate": simulate,
                            "headless": headless,
                            "report_formats": formats
                            or (report_formats or ["xlsx", "csv", "json", "html"]),
                            "report_columns": report_columns,
                            "checks": checks or [],
                            "trace": trace,
                            "video": video,
                            "parallel": parallel,
                            "crawl_pages": crawl_pages,
                            "crawl_depth": crawl_depth,
                            "environments": env_meta,
                        },
                        "cases": job.summary.get("cases", []),
                        "verdicts_min": verdict_min,
                        "failed_ids": failed_ids,
                    }
                )
            except PipelineCancelled:
                # User terminated the run — record it as cancelled, not an error.
                job.status = "cancelled"
                job.finished_at = time.time()
                progress("[cancelled] Run cancelled by user.")
                _append_history(
                    {
                        "job_id": job_id,
                        "run_name": run_name,
                        "created_at": created_at,
                        "finished_at": time.time(),
                        "owner_id": owner_id,
                        "mode": mode,
                        "simulate": simulate,
                        "headless": headless,
                        "environments": env_meta,
                        "formats": [],
                        "passed": 0,
                        "total": 0,
                        "cancelled": True,
                    }
                )
            except Exception as exc:  # noqa: BLE001
                from core.llm import LLMError

                # Known, user-facing errors (quota/expired key/etc.) already carry
                # a clean, actionable message — show it as-is without the class name.
                job.error = (
                    str(exc)
                    if isinstance(exc, LLMError)
                    else f"{type(exc).__name__}: {exc}"
                )
                job.status = "error"
                job.finished_at = time.time()
                progress(f"[error] {job.error}")
                _append_history(
                    {
                        "job_id": job_id,
                        "run_name": run_name,
                        "created_at": created_at,
                        "finished_at": time.time(),
                        "owner_id": owner_id,
                        "mode": mode,
                        "simulate": simulate,
                        "headless": headless,
                        "environments": env_meta,
                        "formats": [],
                        "passed": 0,
                        "total": 0,
                        "error": job.error,
                    }
                )

        threading.Thread(target=worker, daemon=True).start()
        return job_id


manager = JobManager()
