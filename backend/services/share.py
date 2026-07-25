"""Shareable report links.

Creates an unguessable token that lets anyone with the link download a run's
report(s) without signing in. The token maps to the job id (and, when the
artifacts live in the owner's private Supabase Storage, the owner's token so the
backend can proxy them). Tokens are stored in a small local JSON file and can
carry an optional expiry.

This is intentionally simple and dependency-free (stdlib only).
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from typing import Any, Dict, List, Optional

OUT_DIR = os.environ.get("QA_OUTPUT_DIR", "outputs")
SHARES_PATH = os.environ.get("QA_SHARES_PATH", os.path.join(OUT_DIR, "shares.json"))

_lock = threading.Lock()


def _load() -> Dict[str, Any]:
    if not os.path.exists(SHARES_PATH):
        return {}
    try:
        with open(SHARES_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {}


def _save(data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(SHARES_PATH) or ".", exist_ok=True)
    with open(SHARES_PATH, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)


def create(
    job_id: str,
    owner_id: Optional[str],
    owner_token: Optional[str],
    formats: List[str],
    has_screenshots: bool = False,
    expires_in_days: Optional[int] = None,
    passed: Optional[int] = None,
    total: Optional[int] = None,
) -> str:
    """Mint a share token for a run and return it."""
    token = secrets.token_urlsafe(16)
    expires = time.time() + expires_in_days * 86400 if expires_in_days else None
    with _lock:
        data = _load()
        data[token] = {
            "job_id": job_id,
            "owner_id": owner_id,
            "owner_token": owner_token,  # used only to proxy private storage
            "formats": formats,
            "has_screenshots": has_screenshots,
            "passed": passed,  # for the public status badge
            "total": total,
            "created_at": time.time(),
            "expires": expires,
        }
        _save(data)
    return token


def get(token: str) -> Optional[Dict[str, Any]]:
    """Resolve a share token, honoring expiry. Returns None if invalid/expired."""
    with _lock:
        data = _load()
    rec = data.get(token)
    if not rec:
        return None
    exp = rec.get("expires")
    if exp and time.time() > exp:
        return None
    return rec


def revoke(token: str) -> bool:
    with _lock:
        data = _load()
        if token in data:
            del data[token]
            _save(data)
            return True
    return False


def find_for_job(job_id: str) -> Optional[str]:
    """Return an existing (non-expired) token for a job, if any."""
    with _lock:
        data = _load()
    now = time.time()
    for tok, rec in data.items():
        if rec.get("job_id") == job_id and not (
            rec.get("expires") and now > rec["expires"]
        ):
            return tok
    return None
