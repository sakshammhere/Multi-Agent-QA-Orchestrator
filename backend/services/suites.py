"""Saved test suites — a named, re-runnable run configuration.

A "suite" is just a saved run config (mode, plan, target URL(s), checks, report
options) the user can load and re-run later. No secrets are stored: passwords are
stripped before saving (credentials live in their own encrypted store).

Storage, in priority order (mirrors user_settings.py):
  1. Supabase table `qa_suites` (one row per suite, keyed by id, scoped to
     user_id via RLS) when Supabase is configured and the table exists.
  2. Local JSON file (outputs/.suites.json), keyed by uid — the graceful
     fallback so the feature works out of the box.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional

from backend.services import supabase_auth as sb

_FILE = os.environ.get(
    "QA_SUITES_PATH",
    os.path.join(os.environ.get("QA_OUTPUT_DIR", "outputs"), ".suites.json"),
)


def _load_file() -> Dict[str, Any]:
    try:
        if os.path.exists(_FILE):
            with open(_FILE, "r", encoding="utf-8") as fh:
                return json.load(fh) or {}
    except Exception:  # noqa: BLE001
        pass
    return {}


def _save_file(data: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(_FILE) or ".", exist_ok=True)
        with open(_FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
    except Exception as exc:  # noqa: BLE001
        print(f"[suites] could not persist local suites: {exc}")


def _strip_secrets(config: Dict[str, Any]) -> Dict[str, Any]:
    """Never persist passwords inside a suite config."""
    cfg = dict(config or {})
    envs = []
    for e in cfg.get("environments") or []:
        e = dict(e)
        e.pop("password", None)
        envs.append(e)
    if envs:
        cfg["environments"] = envs
    return cfg


def _norm(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": row.get("id"),
        "name": row.get("name"),
        "config": row.get("config") or {},
        "created_at": row.get("created_at"),
    }


def list_suites(user_token: Optional[str], uid: Optional[str]) -> List[Dict[str, Any]]:
    if user_token and uid and sb.configured():
        try:
            return [_norm(r) for r in sb.list_suites(user_token, uid)]
        except Exception as exc:  # noqa: BLE001 - table missing/transport: fall back
            print(f"[suites] supabase read failed, using local store: {exc}")
    if uid:
        rows = list(_load_file().get(uid, {}).values())
        return sorted(rows, key=lambda s: s.get("created_at", 0), reverse=True)
    return []


def save_suite(
    user_token: Optional[str], uid: Optional[str], name: str, config: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    name = (name or "").strip()
    if not uid or not name:
        return None
    sid = uuid.uuid4().hex[:12]
    cfg = _strip_secrets(config)
    created_at = time.time()
    if user_token and sb.configured():
        try:
            if sb.upsert_suite(
                user_token,
                {
                    "id": sid,
                    "user_id": uid,
                    "name": name,
                    "config": cfg,
                },
            ):
                return {
                    "id": sid,
                    "name": name,
                    "config": cfg,
                    "created_at": created_at,
                }
        except Exception as exc:  # noqa: BLE001 - fall back to local
            print(f"[suites] supabase write failed, using local store: {exc}")
    data = _load_file()
    rec = {"id": sid, "name": name, "config": cfg, "created_at": created_at}
    data.setdefault(uid, {})[sid] = rec
    _save_file(data)
    return rec


def delete_suite(user_token: Optional[str], uid: Optional[str], sid: str) -> bool:
    if not uid or not sid:
        return False
    if user_token and sb.configured():
        try:
            sb.delete_suite(user_token, sid)
        except Exception as exc:  # noqa: BLE001
            print(f"[suites] supabase delete failed: {exc}")
    data = _load_file()
    if uid in data and sid in data[uid]:
        data[uid].pop(sid, None)
        _save_file(data)
    return True
