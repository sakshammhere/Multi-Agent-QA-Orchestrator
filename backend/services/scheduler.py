"""Scheduled runs.

A lightweight background scheduler that re-runs a saved QA configuration on a
fixed interval (e.g. every 24h). Schedules are stored in a local JSON file and
carry the owner's request payload plus their token (so persisted reports land in
the right per-user storage folder). A single daemon thread wakes periodically,
fires any due schedules through the existing job manager, and reschedules.

Disable with QA_SCHEDULER=false. Stdlib only.
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from typing import Any, Dict, List, Optional

OUT_DIR = os.environ.get("QA_OUTPUT_DIR", "outputs")
SCHEDULES_PATH = os.environ.get(
    "QA_SCHEDULES_PATH", os.path.join(OUT_DIR, "schedules.json")
)

_lock = threading.Lock()
_thread: Optional[threading.Thread] = None
_stop = threading.Event()


def enabled() -> bool:
    v = os.environ.get("QA_SCHEDULER", "true")
    return v.strip().lower() not in ("0", "false", "no", "off")


def _load() -> Dict[str, Any]:
    if not os.path.exists(SCHEDULES_PATH):
        return {}
    try:
        with open(SCHEDULES_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {}


def _save(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(SCHEDULES_PATH) or ".", exist_ok=True)
    with open(SCHEDULES_PATH, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)


def create(
    owner_id: Optional[str],
    owner_token: Optional[str],
    name: str,
    interval_minutes: int,
    request: Dict[str, Any],
) -> str:
    sid = secrets.token_urlsafe(10)
    now = time.time()
    with _lock:
        data = _load()
        data[sid] = {
            "id": sid,
            "owner_id": owner_id,
            "owner_token": owner_token,
            "name": name,
            "interval_minutes": interval_minutes,
            "request": request,
            "created_at": now,
            "last_run": None,
            "next_run": now + interval_minutes * 60,
        }
        _save(data)
    return sid


def list_for(owner_id: Optional[str]) -> List[Dict[str, Any]]:
    with _lock:
        data = _load()
    out = []
    for rec in data.values():
        if rec.get("owner_id") == owner_id:
            out.append(
                {
                    k: rec[k]
                    for k in (
                        "id",
                        "name",
                        "interval_minutes",
                        "created_at",
                        "last_run",
                        "next_run",
                    )
                    if k in rec
                }
            )
    return sorted(out, key=lambda r: r.get("created_at", 0), reverse=True)


def delete(sid: str, owner_id: Optional[str]) -> bool:
    with _lock:
        data = _load()
        rec = data.get(sid)
        if rec and rec.get("owner_id") == owner_id:
            del data[sid]
            _save(data)
            return True
    return False


# ------------------------------------------------------------------ runner
def _fire(rec: Dict[str, Any]) -> None:
    """Translate a stored request into a job manager run (best-effort)."""
    from backend.services.job_manager import manager
    from backend.services import user_settings
    from utils.schemas import Environment

    req = rec.get("request", {}) or {}
    envs_in = req.get("environments", []) or []
    environments = [
        Environment(
            name=e.get("name", "default"),
            role=e.get("role", "user"),
            base_url=e.get("base_url", ""),
            username=e.get("username", ""),
            password=e.get("password", ""),
        )
        for e in envs_in
    ] or [Environment(name="default", role="user")]
    allowed_checks = {"smoke", "a11y", "visual"}
    owner_token = rec.get("owner_token")
    owner_id = rec.get("owner_id")
    openai_key, openai_base_url, _ = user_settings.resolve_run_key(
        owner_token, owner_id
    )
    if not openai_key:
        raise RuntimeError("The scheduled run's owner has not saved an OpenAI API key.")
    manager.start(
        environments=environments,
        plan_text=req.get("plan_text"),
        document_path=req.get("document_path"),
        github_url=req.get("github_url"),
        simulate=bool(req.get("simulate", False)),
        headless=bool(req.get("headless", True)),
        report_formats=req.get("report_formats") or ["xlsx", "csv", "json", "html"],
        report_columns=req.get("report_columns"),
        user_token=owner_token,
        owner_id=owner_id,
        checks=[c for c in (req.get("checks") or []) if c in allowed_checks],
        trace=bool(req.get("trace", False)),
        video=bool(req.get("video", False)),
        parallel=max(1, min(8, int(req.get("parallel", 1) or 1))),
        openai_key=openai_key,
        openai_base_url=openai_base_url,
    )


def _loop() -> None:
    while not _stop.wait(30):
        try:
            now = time.time()
            with _lock:
                data = _load()
                due = [
                    rec
                    for rec in data.values()
                    if rec.get("next_run") and rec["next_run"] <= now
                ]
                for rec in due:
                    rec["last_run"] = now
                    rec["next_run"] = now + rec.get("interval_minutes", 1440) * 60
                if due:
                    _save(data)
            for rec in due:  # fire outside the lock
                try:
                    _fire(rec)
                    print(
                        f"[scheduler] fired schedule '{rec.get('name')}' ({rec.get('id')})"
                    )
                except Exception as exc:  # noqa: BLE001
                    print(f"[scheduler] failed to fire {rec.get('id')}: {exc}")
        except Exception as exc:  # noqa: BLE001
            print(f"[scheduler] loop error: {exc}")


def start() -> None:
    global _thread
    if not enabled() or (_thread and _thread.is_alive()):
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="qa-scheduler", daemon=True)
    _thread.start()
    print("[scheduler] started")
