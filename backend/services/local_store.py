"""Local fallback storage for account-scoped data when Supabase is unavailable."""

from __future__ import annotations

import json
import os
import uuid
from typing import Any, Dict, List, Optional

OUT_DIR = os.environ.get("QA_OUTPUT_DIR", "outputs")
CREDS_PATH = os.environ.get(
    "QA_LOCAL_CREDS_PATH", os.path.join(OUT_DIR, ".local_credentials.json")
)


def _load() -> Dict[str, Any]:
    if not os.path.exists(CREDS_PATH):
        return {}
    try:
        with open(CREDS_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(CREDS_PATH) or ".", exist_ok=True)
    with open(CREDS_PATH, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    try:
        os.chmod(CREDS_PATH, 0o600)
    except Exception:  # noqa: BLE001
        pass


def list_credentials(uid: Optional[str]) -> List[Dict[str, Any]]:
    if not uid:
        return []
    data = _load().get(uid, {})
    rows = list(data.values())
    return sorted(rows, key=lambda r: r.get("created_at", 0), reverse=True)


def save_credentials(uid: Optional[str], records: List[Dict[str, Any]]) -> bool:
    if not uid:
        return False
    data = _load()
    user_rows = data.setdefault(uid, {})
    for record in records:
        cred_id = record.get("id") or uuid.uuid4().hex[:12]
        user_rows[cred_id] = {
            "id": cred_id,
            "name": record.get("name") or "default",
            "role": record.get("role") or "user",
            "base_url": record.get("base_url") or "",
            "username": record.get("username") or "",
            "password_enc": record.get("password_enc") or "",
            "created_at": record.get("created_at") or __import__("time").time(),
        }
    _save(data)
    return True


def delete_credential(uid: Optional[str], cred_id: str) -> bool:
    if not uid or not cred_id:
        return False
    data = _load()
    rows = data.get(uid) or {}
    if cred_id in rows:
        rows.pop(cred_id, None)
        data[uid] = rows
        _save(data)
        return True
    return False
