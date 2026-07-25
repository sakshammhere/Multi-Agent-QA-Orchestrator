"""Supabase-backed auth + per-user run history (backend proxy).

The browser keeps its custom login page and talks only to our FastAPI, which in
turn talks to Supabase Auth (GoTrue) and the Supabase REST API (PostgREST) over
HTTPS using the project's anon key. No Supabase SDK is needed on the client, and
the project's service-role key / JWT secret are NOT required.

Configuration (env vars, e.g. in a .env file):
    SUPABASE_URL        e.g. https://abcdefgh.supabase.co
    SUPABASE_ANON_KEY   the project's anon/public API key

If these are not set, `configured()` returns False and the app falls back to the
local file-based auth so you are never locked out during setup.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

SUPABASE_URL = (os.environ.get("SUPABASE_URL", "") or "").rstrip("/")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "") or ""
HISTORY_TABLE = os.environ.get("SUPABASE_RUNS_TABLE", "qa_runs")
CREDS_TABLE = os.environ.get("SUPABASE_CREDS_TABLE", "qa_credentials")
SETTINGS_TABLE = os.environ.get("SUPABASE_SETTINGS_TABLE", "qa_settings")
SUITES_TABLE = os.environ.get("SUPABASE_SUITES_TABLE", "qa_suites")

# Short-lived cache of verified tokens to avoid calling GoTrue on every request.
_verify_cache: Dict[str, Dict[str, Any]] = {}  # token -> {"user":..., "exp":ts}
_VERIFY_TTL = 60  # seconds


class AuthError(Exception):
    """User-safe auth failure message."""


def configured() -> bool:
    return bool(SUPABASE_URL and SUPABASE_ANON_KEY)


# ------------------------------------------------------------------ transport
def _request(
    method: str,
    path: str,
    body: Optional[dict] = None,
    token: Optional[str] = None,
    extra_headers: Optional[Dict[str, str]] = None,
) -> Any:
    url = f"{SUPABASE_URL}{path}"
    headers = {
        "apikey": SUPABASE_ANON_KEY,
        "Content-Type": "application/json",
    }
    headers["Authorization"] = f"Bearer {token or SUPABASE_ANON_KEY}"
    if extra_headers:
        headers.update(extra_headers)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:  # 4xx/5xx from Supabase
        raise AuthError(_error_message(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - network/DNS/etc.
        raise AuthError(f"Could not reach Supabase: {exc}") from exc


def _error_message(exc: "urllib.error.HTTPError") -> str:
    try:
        payload = json.loads(exc.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return f"Supabase error ({exc.code})"
    for key in ("error_description", "msg", "message", "error", "hint", "details"):
        val = payload.get(key) if isinstance(payload, dict) else None
        if val:
            return str(val)
    return f"Supabase error ({exc.code})"


# ------------------------------------------------------------------ auth flows
def _session(data: Dict[str, Any]) -> Dict[str, Any]:
    user = data.get("user") or data
    meta = (user.get("user_metadata") or {}) if isinstance(user, dict) else {}
    email = (user.get("email") if isinstance(user, dict) else "") or ""
    name = meta.get("name") or (email.split("@")[0] if email else "User")
    return {
        "token": data.get("access_token"),
        "refresh_token": data.get("refresh_token"),
        "name": name,
        "email": email,
        "id": user.get("id") if isinstance(user, dict) else None,
    }


def signup(name: str, email: str, password: str) -> Dict[str, Any]:
    email = (email or "").strip().lower()
    if not email or "@" not in email:
        raise AuthError("Please enter a valid email address")
    if len(password or "") < 6:
        raise AuthError("Password must be at least 6 characters")
    data = _request(
        "POST",
        "/auth/v1/signup",
        {
            "email": email,
            "password": password,
            "data": {"name": (name or "").strip() or email.split("@")[0]},
        },
    )
    session = _session(data)
    # With email confirmation OFF, signup returns a session immediately.
    if session.get("token"):
        return session
    # With confirmation ON, no session is returned - the user must enter the
    # 6-digit code we just emailed them (verified via verify_code()).
    return {
        "verification_required": True,
        "email": email,
        "message": "Check your email to confirm your account, then sign in.",
    }


def verify_code(email: str, code: str) -> Dict[str, Any]:
    """Confirm a signup with the 6-digit code from the user's email."""

    email = (email or "").strip().lower()
    code = (code or "").strip()
    if not code:
        raise AuthError("Enter the 6-digit code from your email")
    data = _request(
        "POST",
        "/auth/v1/verify",
        {"type": "signup", "email": email, "token": code},
    )
    session = _session(data)
    if not session.get("token"):
        raise AuthError("Invalid or expired code. Request a new one and try again.")
    return session


def resend(email: str) -> Dict[str, Any]:
    """Resend the signup verification code."""

    email = (email or "").strip().lower()
    if not email or "@" not in email:
        raise AuthError("Please enter a valid email address")
    _request("POST", "/auth/v1/resend", {"type": "signup", "email": email})
    return {"status": "sent", "email": email}


def login(email: str, password: str) -> Dict[str, Any]:
    email = (email or "").strip().lower()
    data = _request(
        "POST",
        "/auth/v1/token?grant_type=password",
        {"email": email, "password": password},
    )
    session = _session(data)
    if not session.get("token"):
        raise AuthError("Invalid email or password")
    return session


def refresh(refresh_token: str) -> Dict[str, Any]:
    if not refresh_token:
        raise AuthError("Missing refresh token")
    data = _request(
        "POST",
        "/auth/v1/token?grant_type=refresh_token",
        {"refresh_token": refresh_token},
    )
    session = _session(data)
    if not session.get("token"):
        raise AuthError("Session expired, please sign in again")
    return session


def get_user(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if not token:
        return None
    cached = _verify_cache.get(token)
    now = time.time()
    if cached and cached["exp"] > now:
        return cached["user"]
    try:
        data = _request("GET", "/auth/v1/user", token=token)
    except AuthError:
        _verify_cache.pop(token, None)
        return None
    meta = data.get("user_metadata") or {}
    email = data.get("email") or ""
    user = {
        "id": data.get("id"),
        "email": email,
        "name": meta.get("name") or (email.split("@")[0] if email else "User"),
    }
    _verify_cache[token] = {"user": user, "exp": now + _VERIFY_TTL}
    return user


def logout(token: Optional[str]) -> None:
    if not token:
        return
    _verify_cache.pop(token, None)
    try:
        _request("POST", "/auth/v1/logout", body={}, token=token)
    except AuthError:
        pass


# ------------------------------------------------------------------ history
def insert_run(token: str, record: Dict[str, Any]) -> bool:
    """Insert a run row for the signed-in user (RLS ties it to auth.uid())."""

    try:
        _request(
            "POST",
            f"/rest/v1/{HISTORY_TABLE}",
            body=record,
            token=token,
            extra_headers={"Prefer": "return=minimal"},
        )
        return True
    except AuthError as exc:
        print(f"[supabase] run history insert failed: {exc}")
        return False


def list_runs(token: str) -> List[Dict[str, Any]]:
    """Return the signed-in user's runs, newest first (RLS enforced)."""

    try:
        rows = _request(
            "GET",
            f"/rest/v1/{HISTORY_TABLE}?select=*&order=created_at.desc",
            token=token,
        )
        return rows if isinstance(rows, list) else []
    except AuthError as exc:
        print(f"[supabase] run history read failed: {exc}")
        return []


# ------------------------------------------------------------- credentials
def insert_credentials(token: str, records: List[Dict[str, Any]]) -> bool:
    """Store one or more saved environment credentials for the signed-in user.

    Passwords must already be encrypted (password_enc) by the caller. RLS ties
    each row to auth.uid().
    """

    if not records:
        return True
    try:
        _request(
            "POST",
            f"/rest/v1/{CREDS_TABLE}",
            body=records,
            token=token,
            extra_headers={"Prefer": "return=minimal"},
        )
        return True
    except AuthError as exc:
        print(f"[supabase] credentials insert failed: {exc}")
        return False


def list_credentials(token: str) -> List[Dict[str, Any]]:
    """Return the signed-in user's saved credentials, newest first (RLS enforced)."""

    try:
        rows = _request(
            "GET",
            f"/rest/v1/{CREDS_TABLE}?select=*&order=created_at.desc",
            token=token,
        )
        return rows if isinstance(rows, list) else []
    except AuthError as exc:
        print(f"[supabase] credentials read failed: {exc}")
        return []


def get_user_settings(token: str, uid: str) -> Optional[Dict[str, Any]]:
    """Fetch the signed-in user's settings row, or None. Raises AuthError on
    transport/table errors so callers can fall back to local storage."""

    uid_clean = "".join(ch for ch in str(uid) if ch.isalnum() or ch == "-")
    rows = _request(
        "GET",
        f"/rest/v1/{SETTINGS_TABLE}?select=*&user_id=eq.{uid_clean}&limit=1",
        token=token,
    )
    if isinstance(rows, list) and rows:
        return rows[0]
    return None


def upsert_user_settings(token: str, record: Dict[str, Any]) -> bool:
    """Insert-or-update the signed-in user's settings row (PK = user_id)."""

    _request(
        "POST",
        f"/rest/v1/{SETTINGS_TABLE}?on_conflict=user_id",
        body=record,
        token=token,
        extra_headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
    )
    return True


def list_suites(token: str, uid: str) -> List[Dict[str, Any]]:
    """Return the user's saved test suites, newest first. Raises AuthError on
    transport/table errors so the caller can fall back to local storage."""

    uid_clean = "".join(ch for ch in str(uid) if ch.isalnum() or ch == "-")
    rows = _request(
        "GET",
        f"/rest/v1/{SUITES_TABLE}?select=*&user_id=eq.{uid_clean}&order=created_at.desc",
        token=token,
    )
    return rows if isinstance(rows, list) else []


def upsert_suite(token: str, record: Dict[str, Any]) -> bool:
    """Insert-or-update one saved suite (PK = id). Raises AuthError on failure."""

    _request(
        "POST",
        f"/rest/v1/{SUITES_TABLE}?on_conflict=id",
        body=record,
        token=token,
        extra_headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
    )
    return True


def delete_suite(token: str, suite_id: str) -> bool:
    """Delete one saved suite owned by the signed-in user (RLS enforced)."""

    sid = "".join(ch for ch in str(suite_id) if ch.isalnum() or ch == "-")
    if not sid:
        return False
    _request("DELETE", f"/rest/v1/{SUITES_TABLE}?id=eq.{sid}", token=token)
    return True


def delete_credential(token: str, cred_id: str) -> bool:
    """Delete one saved credential owned by the signed-in user (RLS enforced)."""

    cid = "".join(ch for ch in str(cred_id) if ch.isalnum() or ch == "-")
    if not cid:
        return False
    try:
        _request(
            "DELETE",
            f"/rest/v1/{CREDS_TABLE}?id=eq.{cid}",
            token=token,
            extra_headers={"Prefer": "return=minimal"},
        )
        return True
    except AuthError as exc:
        print(f"[supabase] credentials delete failed: {exc}")
        return False


# ------------------------------------------------------------- github token
def get_github_token(token: str, uid: str) -> Optional[str]:
    """Return the encrypted GitHub token blob for this user, or None."""
    try:
        row = get_user_settings(token, uid)
        if row and row.get("github_token_enc"):
            return row["github_token_enc"]
    except AuthError as exc:
        print(f"[supabase] github token read failed: {exc}")
    return None


def upsert_github_token(token: str, uid: str, enc_token: str) -> bool:
    """Store or clear the encrypted GitHub token for this user."""
    try:
        upsert_user_settings(token, {"user_id": uid, "github_token_enc": enc_token})
        return True
    except AuthError as exc:
        print(f"[supabase] github token write failed: {exc}")
        return False


# -------------------------------------------------------------- jira connection
def get_jira_conn(token: str, uid: str) -> Optional[str]:
    """Return the encrypted Jira connection blob for this user, or None."""
    try:
        row = get_user_settings(token, uid)
        if row and row.get("jira_conn_enc"):
            return row["jira_conn_enc"]
    except AuthError as exc:
        print(f"[supabase] jira conn read failed: {exc}")
    return None


def upsert_jira_conn(token: str, uid: str, enc_conn: str) -> bool:
    """Store or clear the encrypted Jira connection for this user."""
    try:
        upsert_user_settings(token, {"user_id": uid, "jira_conn_enc": enc_conn})
        return True
    except AuthError as exc:
        print(f"[supabase] jira conn write failed: {exc}")
        return False


# ----------------------------------------------------------- llm provider/model
def get_llm_settings(token: str, uid: str) -> Optional[Dict[str, Any]]:
    """Return {llm_provider, llm_model} for this user, or None."""
    try:
        row = get_user_settings(token, uid)
        if row:
            return {
                "llm_provider": row.get("llm_provider") or "openai",
                "llm_model": row.get("llm_model") or "",
            }
    except AuthError as exc:
        print(f"[supabase] llm settings read failed: {exc}")
    return None


def upsert_llm_settings(token: str, uid: str, provider: str, model: str) -> bool:
    """Store the user's chosen LLM provider and model."""
    try:
        upsert_user_settings(
            token,
            {
                "user_id": uid,
                "llm_provider": provider,
                "llm_model": model,
            },
        )
        return True
    except AuthError as exc:
        print(f"[supabase] llm settings write failed: {exc}")
        return False
