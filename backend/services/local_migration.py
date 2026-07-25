"""One-time migration from local JSON stores into Supabase-backed user data."""

from __future__ import annotations

import json
import os
import uuid
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from backend.services import crypto
from backend.services import github_auth as gh
from backend.services import supabase_auth as sb
from backend.services.job_manager import HISTORY_PATH
from backend.services.user_settings import _FILE as SETTINGS_PATH  # type: ignore[attr-defined]
from backend.services.suites import _FILE as SUITES_PATH  # type: ignore[attr-defined]
from backend.services.local_store import CREDS_PATH

OUT_DIR = os.environ.get("QA_OUTPUT_DIR", "outputs")
USERS_PATH = os.environ.get("QA_USERS_PATH", os.path.join(OUT_DIR, "users.json"))
GITHUB_TOKENS_PATH = os.environ.get(
    "QA_GITHUB_TOKENS_PATH",
    os.path.join(os.environ.get("QA_OUTPUT_DIR", "outputs"), ".github_tokens.json"),
)


def _load_json(path: str) -> Any:
    if not os.path.exists(path):
        return {} if path.endswith(".json") else []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
            return data
    except Exception:  # noqa: BLE001
        return {} if path.endswith(".json") else []


def _users() -> Dict[str, Any]:
    data = _load_json(USERS_PATH)
    return data if isinstance(data, dict) else {}


def _single_local_email() -> Optional[str]:
    users = _users()
    emails = [email for email in users.keys() if isinstance(email, str) and email]
    if len(emails) == 1:
        return emails[0]
    return None


def _local_keys(
    uid: Optional[str], email: Optional[str], include_legacy_owner: bool = False
) -> List[str]:
    keys: List[str] = []
    for value in (uid, email):
        if value and value not in keys:
            keys.append(value)
    if include_legacy_owner:
        legacy = _single_local_email()
        if legacy and legacy not in keys:
            keys.append(legacy)
    return keys


def _maybe_decrypt(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if crypto.available():
        try:
            return crypto.decrypt(value)
        except Exception:  # noqa: BLE001
            pass
    return value


def _iter_local_rows(store: Any, keys: Iterable[str]) -> List[Dict[str, Any]]:
    if not isinstance(store, dict):
        return []
    rows: List[Dict[str, Any]] = []
    for key in keys:
        bucket = store.get(key)
        if isinstance(bucket, dict):
            rows.extend([r for r in bucket.values() if isinstance(r, dict)])
    return rows


def _load_runs() -> List[Dict[str, Any]]:
    data = _load_json(HISTORY_PATH)
    return data if isinstance(data, list) else []


def migrate_user_data(
    user_token: Optional[str], uid: Optional[str], email: Optional[str]
) -> Dict[str, int]:
    """Import legacy local JSON data into Supabase for one signed-in user.

    The migration is idempotent: settings/suites use upserts, credentials are
    deduped by their normalized fields, GitHub tokens overwrite the same user
    slot, and runs are skipped when the job_id already exists remotely.
    """

    counts = {"settings": 0, "suites": 0, "credentials": 0, "github": 0, "runs": 0}
    if not (sb.configured() and user_token and uid):
        return counts

    keys = _local_keys(uid, email)
    legacy_keys = _local_keys(uid, email, include_legacy_owner=True)

    # Settings: copy the first matching local settings row into Supabase.
    settings_store = _load_json(SETTINGS_PATH)
    for key in keys:
        row = settings_store.get(key) if isinstance(settings_store, dict) else None
        if not isinstance(row, dict):
            continue
        openai_key = _maybe_decrypt(row.get("openai_key_enc") or "")
        base_url = _maybe_decrypt(row.get("openai_base_url_enc") or "")
        if not openai_key and not base_url:
            continue
        if sb.upsert_user_settings(
            user_token,
            {
                "user_id": uid,
                "openai_key_enc": crypto.encrypt(openai_key) if openai_key else "",
                "openai_base_url_enc": crypto.encrypt(base_url) if base_url else "",
            },
        ):
            counts["settings"] = 1
            break

    # Suites: migrate every saved suite belonging to the local account.
    suites_store = _load_json(SUITES_PATH)
    for key in keys:
        bucket = suites_store.get(key) if isinstance(suites_store, dict) else None
        if not isinstance(bucket, dict):
            continue
        for suite in bucket.values():
            if not isinstance(suite, dict):
                continue
            sid = suite.get("id") or uuid.uuid4().hex[:12]
            name = (suite.get("name") or "").strip()
            if not name:
                continue
            cfg = suite.get("config") or {}
            if sb.upsert_suite(
                user_token, {"id": sid, "user_id": uid, "name": name, "config": cfg}
            ):
                counts["suites"] += 1
        break

    # Saved credentials: compare against the current Supabase rows and insert only new ones.
    creds_store = _load_json(CREDS_PATH)
    local_creds = _iter_local_rows(creds_store, keys)
    if local_creds:
        try:
            remote_creds = sb.list_credentials(user_token)
        except Exception:
            remote_creds = []
        existing: Set[Tuple[str, str, str, str, str]] = set()
        for row in remote_creds or []:
            existing.add(
                (
                    (row.get("name") or "").strip(),
                    (row.get("role") or "").strip(),
                    (row.get("base_url") or "").strip(),
                    (row.get("username") or "").strip(),
                    (row.get("password") or "").strip(),
                )
            )
        to_insert: List[Dict[str, Any]] = []
        for row in local_creds:
            plain_pw = _maybe_decrypt(row.get("password_enc") or "")
            sig = (
                (row.get("name") or "").strip(),
                (row.get("role") or "").strip(),
                (row.get("base_url") or "").strip(),
                (row.get("username") or "").strip(),
                plain_pw,
            )
            if sig in existing:
                continue
            existing.add(sig)
            to_insert.append(
                {
                    "name": row.get("name") or "default",
                    "role": row.get("role") or "user",
                    "base_url": row.get("base_url") or "",
                    "username": row.get("username") or "",
                    "password_enc": crypto.encrypt(plain_pw) if plain_pw else "",
                }
            )
        if to_insert and sb.insert_credentials(user_token, to_insert):
            counts["credentials"] = len(to_insert)

    # GitHub PAT: migrate the current browser/session token if one exists locally.
    github_tokens = _load_json(GITHUB_TOKENS_PATH)
    if isinstance(github_tokens, dict):
        for key in keys:
            enc = github_tokens.get(key)
            if not enc:
                continue
            token = _maybe_decrypt(enc)
            if token and gh.set_token(uid, token):
                counts["github"] = 1
                break

    # Run history: only migrate rows that are already tied to this local identity.
    local_runs = _load_runs()
    if local_runs:
        try:
            remote_job_ids = {
                r.get("job_id") for r in sb.list_runs(user_token) if r.get("job_id")
            }
        except Exception:
            remote_job_ids = set()
        for row in local_runs:
            owner_id = row.get("owner_id")
            if owner_id not in legacy_keys:
                continue
            job_id = row.get("job_id")
            if not job_id or job_id in remote_job_ids:
                continue
            payload = {
                k: row[k]
                for k in (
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
                if k in row
            }
            if payload and sb.insert_run(user_token, payload):
                remote_job_ids.add(job_id)
                counts["runs"] += 1

    return counts
