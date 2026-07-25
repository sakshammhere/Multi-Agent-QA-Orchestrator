"""JIRA connection + test-case creation (Workflow 3, optional).

A user can connect their JIRA Cloud site (base URL + account email + API token +
default project key). We validate the credentials against the JIRA REST API and
store them encrypted at rest (keyed by the signed-in user id), exactly like the
GitHub PAT connection. When connected, the spec workflow can create each designed
test case as a JIRA issue; otherwise it falls back to CSV/XLSX downloads.

Credentials are per-user and never leave the server except as the outbound
Authorization header to the user's own JIRA site.

API token: https://id.atlassian.com/manage-profile/security/api-tokens
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from backend.services import crypto
from backend.services import supabase_auth as sb

_STORE_PATH = os.environ.get(
    "QA_JIRA_STORE_PATH",
    os.path.join(os.environ.get("QA_OUTPUT_DIR", "outputs"), ".jira_conn.json"),
)

# uid -> {base_url, email, token, project_key}
_conns: Dict[str, Dict[str, str]] = {}
_loaded = False


# ------------------------------------------------------------- persistence
def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        if os.path.exists(_STORE_PATH):
            with open(_STORE_PATH, "r", encoding="utf-8") as fh:
                raw = json.load(fh) or {}
            for uid, enc in raw.items():
                dec = crypto.decrypt(enc) if crypto.available() else enc
                if not dec:
                    continue
                try:
                    _conns[uid] = json.loads(dec)
                except Exception:  # noqa: BLE001
                    continue
    except Exception as exc:  # noqa: BLE001
        print(f"[jira] could not load stored connections: {exc}")


def _persist() -> None:
    try:
        os.makedirs(os.path.dirname(_STORE_PATH) or ".", exist_ok=True)
        out = {}
        for uid, conn in _conns.items():
            blob = json.dumps(conn)
            out[uid] = crypto.encrypt(blob) if crypto.available() else blob
        with open(_STORE_PATH, "w", encoding="utf-8") as fh:
            json.dump(out, fh)
        try:
            os.chmod(_STORE_PATH, 0o600)
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        print(f"[jira] could not persist connections: {exc}")


def _load_from_supabase(user_token: str, uid: str) -> Optional[Dict[str, str]]:
    """Try to load the Jira connection for this user from Supabase."""
    if not user_token or not uid or not sb.configured():
        return None
    try:
        enc = sb.get_jira_conn(user_token, uid)
        if enc:
            blob = crypto.decrypt(enc) if crypto.available() else enc
            return json.loads(blob) if blob else None
    except Exception as exc:  # noqa: BLE001
        print(f"[jira] supabase load failed: {exc}")
    return None


def _persist_to_supabase(
    user_token: str, uid: str, conn: Optional[Dict[str, str]]
) -> bool:
    """Store or clear the Jira connection for this user in Supabase."""
    if not user_token or not uid or not sb.configured():
        return False
    try:
        if conn:
            blob = json.dumps(conn)
            enc = crypto.encrypt(blob) if crypto.available() else blob
        else:
            enc = ""
        return sb.upsert_jira_conn(user_token, uid, enc)
    except Exception as exc:  # noqa: BLE001
        print(f"[jira] supabase persist failed: {exc}")
    return False


# --------------------------------------------------------------- REST client
def _normalize_base(base_url: str) -> str:
    return (base_url or "").strip().rstrip("/")


def _auth_header(email: str, token: str) -> str:
    raw = f"{email}:{token}".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


def _request(
    conn: Dict[str, str],
    path: str,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    timeout: int = 25,
) -> Any:
    url = _normalize_base(conn["base_url"]) + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", _auth_header(conn["email"], conn["token"]))
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        body = resp.read().decode("utf-8")
        return json.loads(body) if body else {}


def _validate(conn: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """Return the JIRA account (myself) if the credentials work, else None."""
    try:
        return _request(conn, "/rest/api/3/myself")
    except Exception as exc:  # noqa: BLE001
        print(f"[jira] validation failed: {exc}")
        return None


# --------------------------------------------------------------- public API
def has_conn(uid: Optional[str], user_token: Optional[str] = None) -> bool:
    """Check if this user has a Jira connection (Supabase-first)."""
    if user_token and uid:
        conn = _load_from_supabase(user_token, uid)
        if conn:
            _conns[uid] = conn  # warm local cache
            return True
    _load()
    return bool(uid and _conns.get(uid))


def get_conn(
    uid: Optional[str], user_token: Optional[str] = None
) -> Optional[Dict[str, str]]:
    """Return this user's Jira connection dict (Supabase-first)."""
    if user_token and uid:
        conn = _load_from_supabase(user_token, uid)
        if conn:
            _conns[uid] = conn  # warm local cache
            return conn
    _load()
    return _conns.get(uid or "")


def status(uid: Optional[str]) -> Dict[str, Any]:
    conn = get_conn(uid)
    if not conn:
        return {"connected": False}
    return {
        "connected": True,
        "base_url": conn.get("base_url", ""),
        "email": conn.get("email", ""),
        "project_key": conn.get("project_key", ""),
    }


def connect(
    uid: str,
    base_url: str,
    email: str,
    token: str,
    project_key: str = "",
    user_token: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Validate + store a JIRA connection. Stores to Supabase first if available."""
    base_url = _normalize_base(base_url)
    email = (email or "").strip()
    token = (token or "").strip()
    project_key = (project_key or "").strip().upper()
    if not (uid and base_url and email and token):
        return None
    conn = {
        "base_url": base_url,
        "email": email,
        "token": token,
        "project_key": project_key,
    }
    acct = _validate(conn)
    if not acct:
        return None
    _load()
    _conns[uid] = conn
    _persist()
    if user_token:
        _persist_to_supabase(user_token, uid, conn)
    return {
        "account_id": acct.get("accountId"),
        "display_name": acct.get("displayName"),
        "email": acct.get("emailAddress") or email,
        "project_key": project_key,
    }


def disconnect(uid: Optional[str], user_token: Optional[str] = None) -> None:
    """Remove this user's Jira connection from Supabase and local storage."""
    if user_token and uid and sb.configured():
        try:
            _persist_to_supabase(user_token, uid, None)
        except Exception as exc:  # noqa: BLE001
            print(f"[jira] supabase disconnect failed: {exc}")
    _load()
    if _conns.pop(uid or "", None) is not None:
        _persist()


def list_projects(uid: Optional[str]) -> List[Dict[str, str]]:
    conn = get_conn(uid)
    if not conn:
        return []
    try:
        data = _request(conn, "/rest/api/3/project/search?maxResults=100")
        projects = data.get("values", data) if isinstance(data, dict) else data
        out = []
        for p in projects or []:
            if isinstance(p, dict) and p.get("key"):
                out.append({"key": p["key"], "name": p.get("name") or p["key"]})
        return out
    except Exception as exc:  # noqa: BLE001
        print(f"[jira] list projects failed: {exc}")
        return []


def _adf(text: str) -> Dict[str, Any]:
    """Wrap plain text in Atlassian Document Format (required by API v3)."""
    lines = [ln for ln in (text or "").split("\n")]
    content = []
    for ln in lines:
        node: Dict[str, Any] = {"type": "paragraph"}
        if ln.strip():
            node["content"] = [{"type": "text", "text": ln}]
        content.append(node)
    if not content:
        content = [{"type": "paragraph"}]
    return {"type": "doc", "version": 1, "content": content}


def _project_issue_types(
    conn: Dict[str, str], project_key: str
) -> List[Dict[str, Any]]:
    """Return the issue types available in the project (never raises)."""
    try:
        data = _request(conn, f"/rest/api/3/project/{project_key}")
        return data.get("issueTypes", []) or []
    except Exception as exc:  # noqa: BLE001
        print(f"[jira] could not read project issue types: {exc}")
        return []


def _pick_issue_types(issue_types: List[Dict[str, Any]]) -> Dict[str, str]:
    """Choose the best Epic and child (Story/Task) issue-type NAMES for a project.

    Uses `hierarchyLevel` when present (1 = Epic, 0 = standard, -1 = sub-task) and
    falls back to well-known names. Returns {"epic": name|"", "child": name}.
    """
    epic = ""
    story = ""
    task = ""
    first_standard = ""
    for it in issue_types:
        if it.get("subtask"):
            continue
        name = str(it.get("name") or "").strip()
        if not name:
            continue
        low = name.lower()
        hl = it.get("hierarchyLevel")
        if hl == 1 or low == "epic":
            epic = epic or name
            continue
        if hl == -1:  # sub-task, not usable as a top-level test case
            continue
        # standard level (0) or unknown
        if not first_standard:
            first_standard = name
        if low == "story":
            story = story or name
        elif low == "task":
            task = task or name
    child = story or task or first_standard or "Task"
    return {"epic": epic, "child": child}


def _find_epic_link_field(conn: Dict[str, str], project_key: str) -> str:
    """Discover the classic 'Epic Link' custom field id (company-managed projects).

    Team-managed projects use the native `parent` field instead; this is only a
    fallback. Returns "" when not found.
    """
    try:
        meta = _request(
            conn,
            f"/rest/api/3/issue/createmeta?projectKeys={project_key}"
            "&expand=projects.issuetypes.fields",
        )
    except Exception:  # noqa: BLE001
        return ""
    for proj in meta.get("projects") or []:
        for it in proj.get("issuetypes") or []:
            for fid, fdef in (it.get("fields") or {}).items():
                if str(fdef.get("name") or "").strip().lower() == "epic link":
                    return fid
    return ""


def _issue_description(row: Dict[str, Any]) -> str:
    parts = []
    if row.get("description"):
        parts.append(str(row["description"]))
    if row.get("preconditions"):
        parts.append(f"Preconditions: {row['preconditions']}")
    if row.get("test_data"):
        parts.append(f"Test data: {row['test_data']}")
    steps = row.get("steps") or []
    if steps:
        parts.append("Steps:")
        parts += [f"{i}. {s}" for i, s in enumerate(steps, start=1)]
    if row.get("expected_result"):
        parts.append(f"Expected result: {row['expected_result']}")
    parts.append(
        f"Category: {row.get('category', 'Functional')} · Priority: {row.get('priority', 'Medium')}"
    )
    return "\n".join(parts)


def _bool_env(name: str, default: bool) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() not in ("0", "false", "no", "off", "")


def _http_detail(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        try:
            detail = exc.read().decode("utf-8")[:400]
        except Exception:  # noqa: BLE001
            detail = str(exc)
        return f"HTTP {exc.code}: {detail}"
    return str(exc)


def _create_issue(conn: Dict[str, str], fields: Dict[str, Any]) -> str:
    """Create one issue and return its key ("" on soft failure). Raises on HTTP error."""
    res = _request(conn, "/rest/api/3/issue", method="POST", payload={"fields": fields})
    return res.get("key") or ""


def create_test_cases(
    uid: Optional[str],
    rows: List[Dict[str, Any]],
    issue_type: str = "Task",
    progress: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Create a JIRA issue hierarchy for the designed test cases.

    By default (QA_JIRA_GROUP_EPICS=true) each spec MODULE becomes an Epic and
    every test case becomes a Story/Task linked to its module's Epic. When the
    project has no Epic type, or grouping is disabled, cases are created as flat
    issues. Epic linking tries the team-managed `parent` field first and falls
    back to the classic 'Epic Link' custom field, then to no link — so partial
    success is always preserved.

    Never raises: individual failures are counted and reported. Requires a
    connected JIRA + a project key.
    """
    progress = progress or (lambda _m: None)
    conn = get_conn(uid)
    if not conn:
        return {"created": 0, "failed": 0, "error": "JIRA is not connected."}
    project_key = conn.get("project_key", "")
    if not project_key:
        return {
            "created": 0,
            "failed": 0,
            "error": "No JIRA project key set. Reconnect JIRA with a project key.",
        }

    base = _normalize_base(conn["base_url"])
    issue_types = _project_issue_types(conn, project_key)
    picked = _pick_issue_types(issue_types)
    child_type = (
        os.environ.get("QA_JIRA_ISSUE_TYPE") or issue_type or picked["child"] or "Task"
    ).strip()
    epic_type = (os.environ.get("QA_JIRA_EPIC_TYPE") or picked["epic"] or "").strip()
    group_epics = _bool_env("QA_JIRA_GROUP_EPICS", True) and bool(epic_type)

    created: List[Dict[str, str]] = []
    epics_created: List[Dict[str, str]] = []
    failed = 0
    first_error = ""

    def _url(key: str) -> str:
        return f"{base}/browse/{key}"

    # ---- 1) One Epic per module (best-effort) ----
    epic_by_module: Dict[str, str] = {}
    if group_epics:
        modules: List[str] = []
        for r in rows:
            m = str(r.get("module") or "General").strip() or "General"
            if m not in modules:
                modules.append(m)
        progress(f"[jira] Creating {len(modules)} epic(s) in project {project_key}…")
        for m in modules:
            fields = {
                "project": {"key": project_key},
                "summary": f"{m} — test coverage"[:250],
                "description": _adf(f"Test cases designed for the '{m}' module."),
                "issuetype": {"name": epic_type},
            }
            try:
                key = _create_issue(conn, fields)
                if key:
                    epic_by_module[m] = key
                    epics_created.append({"key": key, "url": _url(key), "module": m})
            except Exception as exc:  # noqa: BLE001 - epics are optional
                if not first_error:
                    first_error = _http_detail(exc)
                progress(
                    f"[jira] epic '{m}' failed ({_http_detail(exc)}); "
                    "cases will be created without an epic"
                )
        if not epic_by_module:
            group_epics = False  # epics unsupported here; fall back to flat issues

    # ---- 2) Each test case as a Story/Task, linked to its module epic ----
    epic_link_field = ""  # classic 'Epic Link' custom field, discovered on demand
    # link_mode: "parent" (team-managed) | "epiclink" (classic) | "none"
    link_mode = "parent" if epic_by_module else "none"

    def _child_fields(row: Dict[str, Any], epic_key: str, mode: str) -> Dict[str, Any]:
        f: Dict[str, Any] = {
            "project": {"key": project_key},
            "summary": f"[{row.get('category', 'Test')}] {row.get('title', 'Test case')}"[
                :250
            ],
            "description": _adf(_issue_description(row)),
            "issuetype": {"name": child_type},
        }
        if epic_key and mode == "parent":
            f["parent"] = {"key": epic_key}
        elif epic_key and mode == "epiclink" and epic_link_field:
            f[epic_link_field] = epic_key
        return f

    progress(
        f"[jira] Creating {len(rows)} test case(s) as '{child_type}' in {project_key}…"
    )
    for row in rows:
        module = str(row.get("module") or "General").strip() or "General"
        epic_key = epic_by_module.get(module, "")
        key = ""
        # Try the current link mode; downgrade gracefully on failure so a case
        # is still created even if it can't be linked to its epic.
        modes = [link_mode]
        if epic_key:
            for m in ("parent", "epiclink", "none"):
                if m not in modes:
                    modes.append(m)
        last_exc: Optional[Exception] = None
        for mode in modes:
            if mode == "epiclink" and not epic_link_field:
                epic_link_field = _find_epic_link_field(conn, project_key)
                if not epic_link_field:
                    continue
            try:
                key = _create_issue(conn, _child_fields(row, epic_key, mode))
                if key:
                    if epic_key and mode != "none":
                        link_mode = mode  # lock the working strategy for the rest
                    break
            except Exception as exc:  # noqa: BLE001 - try a simpler link mode
                last_exc = exc
                continue
        if key:
            created.append({"key": key, "url": _url(key), "module": module})
        else:
            failed += 1
            if last_exc and not first_error:
                first_error = _http_detail(last_exc)

    progress(
        f"[jira] Created {len(epics_created)} epic(s) and {len(created)} test case(s)"
        + (f", {failed} failed" if failed else "")
        + "."
    )
    return {
        "created": len(created),
        "epics": len(epics_created),
        "failed": failed,
        "issues": created,
        "epic_issues": epics_created,
        "project_key": project_key,
        "error": first_error if failed and not created else "",
    }
