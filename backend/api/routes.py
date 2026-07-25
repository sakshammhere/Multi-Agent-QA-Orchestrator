"""HTTP API for the QA orchestrator."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel

from backend.services import auth
from backend.services import copilot as copilot_svc
from backend.services import crypto
from backend.services import email_svc
from backend.services import github_auth as gh
from backend.services import jira_svc
from backend.services import local_migration
from backend.services import user_settings as usettings
from backend.services import scheduler as sched
from backend.services import share as share_svc
from backend.services import suites as suites_svc
from backend.services import supabase_auth as sb
from backend.services import supabase_storage as storage
from backend.services import voice as voice_svc
from backend.services.job_manager import manager
from core.llm import LLMError
from parsers.document_parser import parse_document
from parsers.github_source import repo_status
from utils.schemas import Environment

router = APIRouter(prefix="/api")

UPLOAD_DIR = "outputs/uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)

# Gate the app behind login by default (set AUTH_ENABLED=false to bypass).
AUTH_REQUIRED = os.environ.get("AUTH_ENABLED", "true").lower() not in (
    "0",
    "false",
    "no",
)
_AUTH_ERRORS = (sb.AuthError, auth.AuthError)


# --------------------------------------------------------------------- auth
class SignupIn(BaseModel):
    name: str = ""
    email: str
    password: str


class LoginIn(BaseModel):
    email: str
    password: str


class RefreshIn(BaseModel):
    refresh_token: str


class VerifyIn(BaseModel):
    email: str
    token: str


class ResendIn(BaseModel):
    email: str


def _bearer(authorization: Optional[str]) -> Optional[str]:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def _provider_name() -> str:
    return "supabase" if sb.configured() else "local"


def _user_scope(user: Dict[str, Any]) -> Optional[str]:
    uid = (user or {}).get("id")
    if uid:
        return str(uid)
    email = (user or {}).get("email") or ""
    return email or None


def _verify(token: Optional[str]) -> Optional[Dict[str, Any]]:
    if sb.configured():
        return sb.get_user(token)
    return auth.verify(token)


@router.post("/auth/signup")
def auth_signup(body: SignupIn) -> Dict[str, Any]:
    try:
        if sb.configured():
            session = sb.signup(body.name, body.email, body.password)
            if session.get("token"):
                local_migration.migrate_user_data(
                    session.get("token"), session.get("id"), session.get("email")
                )
            return session
        return auth.signup(body.name, body.email, body.password)
    except _AUTH_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/auth/login")
def auth_login(body: LoginIn) -> Dict[str, Any]:
    try:
        if sb.configured():
            session = sb.login(body.email, body.password)
            if session.get("token"):
                local_migration.migrate_user_data(
                    session.get("token"), session.get("id"), session.get("email")
                )
            return session
        return auth.login(body.email, body.password)
    except _AUTH_ERRORS as exc:
        raise HTTPException(status_code=401, detail=str(exc))


@router.post("/auth/refresh")
def auth_refresh(body: RefreshIn) -> Dict[str, Any]:
    if not sb.configured():
        raise HTTPException(
            status_code=400, detail="Refresh not supported without Supabase"
        )
    try:
        return sb.refresh(body.refresh_token)
    except _AUTH_ERRORS as exc:
        raise HTTPException(status_code=401, detail=str(exc))


@router.post("/auth/verify")
def auth_verify(body: VerifyIn) -> Dict[str, Any]:
    """Confirm a signup with the 6-digit code emailed to the user."""

    if not sb.configured():
        raise HTTPException(
            status_code=400, detail="Email verification requires Supabase"
        )
    try:
        return sb.verify_code(body.email, body.token)
    except _AUTH_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/auth/resend")
def auth_resend(body: ResendIn) -> Dict[str, Any]:
    """Resend the signup verification code."""

    if not sb.configured():
        raise HTTPException(
            status_code=400, detail="Email verification requires Supabase"
        )
    try:
        return sb.resend(body.email)
    except _AUTH_ERRORS as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/auth/me")
def auth_me(authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    user = _verify(_bearer(authorization))
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    if sb.configured() and user.get("id"):
        local_migration.migrate_user_data(
            _bearer(authorization), user.get("id"), user.get("email")
        )
    return {
        "name": user.get("name"),
        "email": user.get("email"),
        "id": user.get("id"),
        "provider": _provider_name(),
    }


@router.post("/auth/logout")
def auth_logout(authorization: Optional[str] = Header(None)) -> Dict[str, str]:
    token = _bearer(authorization)
    if sb.configured():
        sb.logout(token)
    else:
        auth.logout(token)
    return {"status": "ok"}


def require_user(authorization: Optional[str] = Header(None)) -> Dict[str, Any]:
    """FastAPI dependency: return the signed-in user (or a guest if auth is off)."""

    if not AUTH_REQUIRED:
        return {
            "name": "Guest",
            "email": "",
            "id": None,
            "token": _bearer(authorization),
        }
    token = _bearer(authorization)
    user = _verify(token)
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return {**user, "token": token}


def require_github_actor(
    authorization: Optional[str] = Header(None),
    github_principal: Optional[str] = Header(None, alias="X-QA-GitHub-Principal"),
) -> Dict[str, Any]:
    """Return the signed-in user when available, otherwise a browser-scoped guest.

    GitHub PAT connect is intentionally available without a separate app login.
    When the browser sends a guest principal, we use that as the storage key so
    the token stays encrypted on the server and survives page reloads.
    """

    token = _bearer(authorization)
    if token:
        user = _verify(token)
        if user and user.get("id"):
            return {**user, "token": token}
    guest_id = (github_principal or "").strip()
    if guest_id:
        return {"name": "Guest", "email": "", "id": guest_id, "token": token}
    if not AUTH_REQUIRED:
        return {"name": "Guest", "email": "", "id": None, "token": token}
    raise HTTPException(status_code=401, detail="Not authenticated")


# ------------------------------------------------------------- GitHub OAuth
def _github_token_for(user: Dict[str, Any]) -> Optional[str]:
    return gh.get_token(user.get("id"), user.get("token"))


@router.get("/github/check")
def github_check(
    url: str, user: Dict[str, Any] = Depends(require_github_actor)
) -> Dict[str, Any]:
    """Probe whether a repo is readable (public, or private + connected).

    Drives the GitHub tab: enable Run when accessible, otherwise prompt the user
    to connect GitHub (a Personal Access Token always works; OAuth too if set).
    """

    connected = gh.has_token(user.get("id"), user.get("token"))
    status = repo_status(url, token=_github_token_for(user))
    status["oauth_configured"] = gh.oauth_configured()
    status["connected"] = connected
    status["can_connect"] = True  # PAT connect is always available
    # We need the user to connect whenever the repo isn't readable and they
    # aren't already connected (covers private repos AND anonymous rate limits).
    status["needs_login"] = bool(status.get("needs_auth") and not connected)
    return status


@router.get("/github/status")
def github_status(
    user: Dict[str, Any] = Depends(require_github_actor),
) -> Dict[str, Any]:
    acct = (
        gh.account(user.get("id"), user.get("token"))
        if gh.has_token(user.get("id"), user.get("token"))
        else None
    )
    return {
        "configured": gh.oauth_configured(),  # OAuth available?
        "pat_supported": True,  # token connect always available
        "connected": bool(acct),
        "login": (acct or {}).get("login"),
    }


class GithubConnectIn(BaseModel):
    token: str


@router.post("/github/connect")
def github_connect(
    body: GithubConnectIn, user: Dict[str, Any] = Depends(require_github_actor)
) -> Dict[str, Any]:
    """Connect GitHub with a Personal Access Token (no OAuth app needed)."""

    if not user.get("id"):
        raise HTTPException(
            status_code=400, detail="Could not identify this browser session."
        )
    acct = gh.set_token(user["id"], body.token, user_token=user.get("token"))
    if not acct:
        raise HTTPException(
            status_code=400,
            detail="That token didn't work. Create one at github.com/settings/tokens "
            "with 'repo' scope, then paste it here.",
        )
    return {"connected": True, "login": acct.get("login"), "name": acct.get("name")}


@router.get("/github/repos")
def github_repos(
    user: Dict[str, Any] = Depends(require_github_actor),
) -> Dict[str, Any]:
    """List the connected user's repositories for the picker dropdown."""

    if not gh.has_token(user.get("id"), user.get("token")):
        return {"connected": False, "repos": []}
    return {
        "connected": True,
        "repos": gh.list_repos(user.get("id"), user_token=user.get("token")),
    }


@router.post("/github/disconnect")
def github_disconnect(
    user: Dict[str, Any] = Depends(require_github_actor),
) -> Dict[str, str]:
    gh.clear_token(user.get("id"), user_token=user.get("token"))
    return {"status": "ok"}


def _popup_html(title: str, message: str, ok: bool) -> str:
    """A tiny self-closing page for the OAuth popup that notifies the opener."""

    payload = "{ source: 'github-oauth', ok: %s }" % ("true" if ok else "false")
    color = "#16a34a" if ok else "#dc2626"
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:#0b1220;
color:#e5e7eb;display:grid;place-items:center;height:100vh;margin:0}}
.card{{text-align:center;max-width:360px;padding:28px}}
.dot{{width:44px;height:44px;border-radius:50%;background:{color};margin:0 auto 14px;
display:grid;place-items:center;color:#fff;font-size:24px}}</style></head>
<body><div class="card"><div class="dot">{'✓' if ok else '×'}</div>
<h2>{title}</h2><p style="opacity:.8">{message}</p></div>
<script>try{{window.opener&&window.opener.postMessage({payload},'*');}}catch(e){{}}
setTimeout(function(){{window.close();}},900);</script></body></html>"""


@router.get("/auth/github/login")
def github_login(token: Optional[str] = None) -> Response:
    """Kick off the OAuth flow. `token` is the signed-in user's Supabase JWT."""

    if not gh.configured():
        return HTMLResponse(
            _popup_html(
                "GitHub not configured",
                "Set GITHUB_OAUTH_CLIENT_ID and GITHUB_OAUTH_CLIENT_SECRET on the server.",
                ok=False,
            ),
            status_code=400,
        )
    user = _verify(token)
    if not user or not user.get("id"):
        return HTMLResponse(
            _popup_html(
                "Please sign in first",
                "Your session wasn't recognized. Sign in again, then retry.",
                ok=False,
            ),
            status_code=401,
        )
    return RedirectResponse(gh.start_authorization(user["id"]), status_code=302)


@router.get("/auth/github/callback")
def github_callback(
    code: Optional[str] = None, state: Optional[str] = None, error: Optional[str] = None
) -> Response:
    if error:
        return HTMLResponse(_popup_html("GitHub sign-in cancelled", error, ok=False))
    if not code or not state:
        return HTMLResponse(
            _popup_html("Sign-in failed", "Missing code or state.", ok=False),
            status_code=400,
        )
    uid = gh.complete_authorization(code, state)
    if not uid:
        return HTMLResponse(
            _popup_html(
                "Sign-in failed",
                "Could not complete GitHub authorization. Please try again.",
                ok=False,
            ),
            status_code=400,
        )
    return HTMLResponse(
        _popup_html(
            "Connected to GitHub",
            "You can close this window and run your tests.",
            ok=True,
        )
    )


# ------------------------------------------------------------------- JIRA
class JiraConnectIn(BaseModel):
    base_url: str
    email: str
    token: str
    project_key: str = ""


@router.get("/jira/status")
def jira_status(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    return jira_svc.status(_user_scope(user))


@router.post("/jira/connect")
def jira_connect(
    body: JiraConnectIn, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    uid = _user_scope(user)
    if not uid:
        raise HTTPException(status_code=400, detail="Sign in first, then connect JIRA.")
    acct = jira_svc.connect(
        uid,
        body.base_url,
        body.email,
        body.token,
        body.project_key,
        user_token=user.get("token"),
    )
    if not acct:
        raise HTTPException(
            status_code=400,
            detail="Could not connect to JIRA. Check the site URL, your account email, and the API "
            "token (create one at id.atlassian.com/manage-profile/security/api-tokens).",
        )
    return {"connected": True, **acct}


@router.post("/jira/disconnect")
def jira_disconnect(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, str]:
    jira_svc.disconnect(_user_scope(user), user_token=user.get("token"))
    return {"status": "ok"}


@router.get("/jira/projects")
def jira_projects(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    return {"projects": jira_svc.list_projects(_user_scope(user))}


class EnvironmentIn(BaseModel):
    name: str = "default"
    role: str = "user"
    base_url: str = ""
    username: str = ""
    password: str = ""


class RunRequest(BaseModel):
    # Three product workflows: functional (execute a plan/site), repo (GitHub
    # static analysis + unit tests), spec (BRD/FSD/TSD → designed test cases).
    workflow: str = "functional"  # functional | repo | spec
    run_name: Optional[str] = None  # optional human label; auto-derived if omitted
    mode: str = "generate"  # plan | document | generate | github
    plan_text: Optional[str] = None
    document_path: Optional[str] = None
    github_url: Optional[str] = None
    environments: List[EnvironmentIn] = []
    simulate: bool = False  # REAL Playwright by default
    headless: bool = True
    report_formats: List[str] = ["xlsx", "csv", "json", "html"]
    report_columns: Optional[List[str]] = None
    checks: List[str] = []  # extra: smoke | a11y | visual
    trace: bool = False
    video: bool = False
    parallel: int = 1
    crawl_pages: Optional[int] = None  # "Test a site" crawl scope
    crawl_depth: Optional[int] = None
    cases: Optional[List[Dict[str, Any]]] = None  # re-run: execute these cases directly
    # Workflow 3 (spec → test-case design):
    spec_categories: Optional[List[str]] = (
        None  # Functional|Positive|Negative|Edge|UI|Smoke
    )
    jira_push: bool = False  # create designed cases in JIRA


@router.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


# ------------------------------------------------------- LLM key (per user)
class OpenAIKeyIn(BaseModel):
    api_key: str
    base_url: str = ""  # optional custom OpenAI-compatible gateway
    provider: str = "openai"  # openai | groq | gemini
    model: str = ""  # model ID; empty = server default


def _normalize_base_url(base_url: str) -> str:
    """Trim and drop a trailing slash; empty means the standard endpoint."""
    return (base_url or "").strip().rstrip("/")


def _validate_openai_key(key: str, base_url: str = "") -> None:
    """Cheap validation: list models on the given (or standard) OpenAI endpoint."""
    import urllib.request, urllib.error  # noqa: E401
    import json

    root = _normalize_base_url(base_url) or "https://api.openai.com/v1"
    req = urllib.request.Request(f"{root}/models")
    req.add_header("Authorization", f"Bearer {key}")
    req.add_header("User-Agent", "QA-Agent-System/1.0")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
            if resp.status != 200:
                raise ValueError(f"HTTP {resp.status}")
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode("utf-8"))
            msg = body.get("error", {}).get("message") or body.get("error") or str(exc)
        except Exception:
            msg = str(exc)
        raise ValueError(f"API Error: {msg}")
    except Exception as exc:  # noqa: BLE001
        raise ValueError(str(exc))


@router.get("/settings/openai")
def openai_key_status(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    """Return the current LLM key status including provider and model."""
    key, _, source, provider, model = usettings.resolve_run_key(
        user.get("token"), user.get("id")
    )
    user_key = usettings.get_openai_key(user.get("token"), user.get("id"))
    return {
        "has_key": bool(key),
        "source": source,
        "user_key_set": bool(user_key),
        "masked": usettings.masked(user_key or ""),
        "base_url": usettings.get_openai_base_url(user.get("token"), user.get("id"))
        or "",
        "provider": usettings.get_llm_provider(user.get("token"), user.get("id")),
        "model": usettings.get_llm_model(user.get("token"), user.get("id")),
        "provider_models": {
            k: [m[0] for m in v] for k, v in usettings.PROVIDER_MODELS.items()
        },
    }


@router.post("/settings/openai")
def openai_key_save(
    body: OpenAIKeyIn, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    key = (body.api_key or "").strip()
    provider = (body.provider or "openai").strip().lower()
    model = (body.model or "").strip()
    # Auto-derive base_url from provider if not explicitly supplied
    auto_base = usettings.PROVIDER_BASE_URLS.get(provider, "")
    base_url = _normalize_base_url(body.base_url) or auto_base
    if not key:
        raise HTTPException(status_code=400, detail="Paste your API key.")
    if not user.get("id"):
        raise HTTPException(status_code=400, detail="Sign in first, then add your key.")
    try:
        _validate_openai_key(key, base_url)
    except ValueError as exc:
        provider_labels = {
            "openai": "platform.openai.com/api-keys",
            "groq": "console.groq.com/keys",
            "gemini": "aistudio.google.com/app/apikey",
        }
        key_url = provider_labels.get(provider, "your provider's dashboard")
        endpoint = base_url or "api.openai.com"
        raise HTTPException(
            status_code=400,
            detail=f"Validation failed against {endpoint}. Error: {exc}. "
            f"Check the key and try again. Get a key at {key_url}.",
        )
    if not usettings.set_openai_key(
        user.get("token"), user.get("id"), key, base_url, provider=provider, model=model
    ):
        raise HTTPException(
            status_code=400, detail="Could not save your key. Please try again."
        )
    return {
        "saved": True,
        "masked": usettings.masked(key),
        "base_url": base_url,
        "provider": provider,
        "model": model,
    }


@router.delete("/settings/openai")
def openai_key_delete(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, str]:
    usettings.clear_openai_key(user.get("token"), user.get("id"))
    return {"status": "ok"}


# ------------------------------------------------------------------- copilot
class CopilotIn(BaseModel):
    message: str
    history: List[Dict[str, Any]] = []
    context: Dict[str, Any] = {}


def _copilot_history_context(user: Dict[str, Any]) -> Dict[str, Any]:
    """Authoritative run-history summary so the Copilot can answer questions like
    'how many pipelines were run?' regardless of which page the user is on."""
    from datetime import datetime, timezone

    try:
        from backend.services.job_manager import read_history

        runs = read_history(_user_scope(user)) or []
    except Exception:  # noqa: BLE001
        runs = []

    def num(v: Any) -> float:
        try:
            return float(v or 0)
        except (TypeError, ValueError):
            return 0.0

    ok_runs = [r for r in runs if not r.get("error")]
    tests_exec = int(sum(num(r.get("total")) for r in ok_runs))
    tests_pass = int(sum(num(r.get("passed")) for r in ok_runs))
    fb = int(sum(max(0.0, num(r.get("total")) - num(r.get("passed"))) for r in ok_runs))
    tokens = int(
        sum(
            num(r.get("token_total"))
            or sum(num(e.get("total_tokens")) for e in (r.get("token_usage") or []))
            for r in runs
        )
    )
    last_at = max((num(r.get("created_at")) for r in runs), default=0.0)

    def iso(ts: float) -> Optional[str]:
        if not ts:
            return None
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        except Exception:  # noqa: BLE001
            return None

    recent = []
    for r in runs[:10]:  # read_history returns newest first
        recent.append(
            {
                "job_id": r.get("job_id"),
                "when": iso(num(r.get("created_at"))),
                "mode": r.get("mode"),
                "execution": "simulated" if r.get("simulate") else "real browser",
                "passed": int(num(r.get("passed"))),
                "total": int(num(r.get("total"))),
                "status": (
                    "error"
                    if r.get("error")
                    else "cancelled" if r.get("cancelled") else "completed"
                ),
            }
        )

    return {
        "total_runs": len(runs),
        "real_runs": sum(1 for r in runs if not r.get("simulate")),
        "simulated_runs": sum(1 for r in runs if r.get("simulate")),
        "errored_runs": sum(1 for r in runs if r.get("error")),
        "cancelled_runs": sum(1 for r in runs if r.get("cancelled")),
        "tests_executed": tests_exec,
        "tests_passed": tests_pass,
        "tests_failed_or_blocked": fb,
        "overall_pass_rate_pct": (
            round((tests_pass / tests_exec) * 100, 1) if tests_exec else 0
        ),
        "tokens_total": tokens,
        "last_run_at": iso(last_at),
        "recent_runs": recent,
    }


@router.post("/copilot")
def copilot_chat(
    body: CopilotIn, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    """One-shot Copilot reply, optionally proposing a UI action to confirm."""

    if not (body.message or "").strip():
        raise HTTPException(status_code=400, detail="Empty message")
    key, base_url, _, provider, model = usettings.resolve_run_key(
        user.get("token"), user.get("id")
    )
    if not key:
        raise HTTPException(
            status_code=400,
            detail="NO_OPENAI_KEY: Add your OpenAI API key in Settings to use the Copilot.",
        )
    # Enrich the client snapshot with an authoritative run-history summary the
    # frontend can't see (spans every past run, not just the current one).
    context = dict(body.context or {})
    context["history_stats"] = _copilot_history_context(user)
    try:
        return copilot_svc.respond(
            body.message,
            body.history,
            context,
            api_key=key,
            base_url=base_url,
            provider=provider,
            model=model,
        )
    except LLMError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Copilot error: {exc}")


# ------------------------------------------------------------------- voice
@router.post("/transcribe")
async def transcribe_audio(
    audio: UploadFile = File(...),
    user: Dict[str, Any] = Depends(require_user),
) -> Dict[str, str]:
    """Speech-to-text fallback for browsers without the Web Speech API.

    Transcribes an uploaded audio clip using the signed-in user's own OpenAI
    key, so the voice-over feature works everywhere.
    """

    key, base_url, _, _, _ = usettings.resolve_run_key(
        user.get("token"), user.get("id")
    )
    if not key:
        raise HTTPException(
            status_code=400,
            detail="NO_OPENAI_KEY: Add your OpenAI API key in Settings to use voice input.",
        )
    try:
        data = await audio.read()
        text = voice_svc.transcribe(
            data,
            filename=audio.filename or "speech.webm",
            api_key=key,
            base_url=base_url,
        )
    except LLMError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Transcription error: {exc}")
    return {"text": text}


@router.post("/upload")
async def upload(
    file: UploadFile = File(...), user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    dest = os.path.join(UPLOAD_DIR, file.filename)
    with open(dest, "wb") as fh:
        fh.write(await file.read())
    try:
        parsed = parse_document(dest)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"Could not parse file: {exc}")
    preview = (
        parsed.text[:800]
        if parsed.text
        else f"{len(parsed.test_cases)} structured test cases"
    )
    return {
        "document_path": dest,
        "doc_type": parsed.doc_type.value,
        "test_case_count": len(parsed.test_cases),
        "preview": preview,
    }


@router.post("/run")
def run(
    req: RunRequest, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, str]:
    environments = [
        Environment(
            name=e.name,
            role=e.role,
            base_url=e.base_url,
            username=e.username,
            password=e.password,
        )
        for e in req.environments
    ] or [Environment(name="default", role="user")]

    # Bring-your-own-key: only the authenticated user's saved key may run QA.
    # Block early with a machine-readable marker so the UI can prompt for a key.
    key, base_url, source, provider, model = usettings.resolve_run_key(
        user.get("token"), user.get("id")
    )
    if not key:
        raise HTTPException(
            status_code=400,
            detail="NO_OPENAI_KEY: Add your API key in Settings to run tests.",
        )

    allowed_checks = {"smoke", "a11y", "visual"}
    checks = [c for c in (req.checks or []) if c in allowed_checks]
    workflow = (
        req.workflow if req.workflow in ("functional", "repo", "spec") else "functional"
    )
    jira_push = bool(req.jira_push) and workflow == "spec"
    job_id = manager.start(
        environments=environments,
        plan_text=req.plan_text,
        document_path=req.document_path,
        github_url=req.github_url,
        simulate=req.simulate,
        headless=req.headless,
        report_formats=req.report_formats,
        report_columns=req.report_columns,
        user_token=user.get("token") if sb.configured() else None,
        github_token=_github_token_for(user),
        checks=checks,
        trace=bool(req.trace),
        video=bool(req.video),
        parallel=max(1, min(8, int(req.parallel or 1))),
        openai_key=key,
        openai_base_url=base_url,
        openai_provider=provider,
        openai_model=model,
        crawl_pages=(
            max(1, min(60, int(req.crawl_pages))) if req.crawl_pages else None
        ),
        crawl_depth=(
            max(0, min(5, int(req.crawl_depth)))
            if req.crawl_depth is not None
            else None
        ),
        cases=req.cases or None,
        owner_id=_user_scope(user),
        run_name=(req.run_name or None),
        workflow=workflow,
        spec_categories=req.spec_categories or None,
        jira_push=jira_push,
        jira_uid=_user_scope(user) if jira_push else None,
    )
    return {"job_id": job_id}


@router.get("/runs/{job_id}/spec")
def run_spec(
    job_id: str, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    """Return a past run's saved spec (config + cases + failed ids) for re-running.

    Passwords are never included; the caller re-supplies them when needed.
    """
    from backend.services.job_manager import read_runspec

    spec = read_runspec(job_id, owner_id=_user_scope(user))
    if not spec:
        raise HTTPException(
            status_code=404, detail="No re-run details saved for this run."
        )
    return spec


@router.post("/jobs/{job_id}/cancel")
def cancel_job(
    job_id: str, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, str]:
    """Terminate a running pipeline; its status becomes 'cancelled'."""
    outcome = manager.cancel(job_id, owner_id=_user_scope(user))
    if outcome == "unknown":
        raise HTTPException(status_code=404, detail="Unknown job")
    if outcome == "forbidden":
        raise HTTPException(status_code=403, detail="Not your run")
    if outcome == "not_running":
        raise HTTPException(status_code=409, detail="This run has already finished.")
    return {"status": "cancelling"}


@router.get("/jobs/{job_id}")
def job_status(
    job_id: str, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    job = manager.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Unknown job")
    return {
        "id": job.id,
        "name": job.name,
        "status": job.status,
        "progress": job.progress,
        "progress_ts": job.progress_ts,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
        "summary": job.summary,
        "error": job.error,
        "has_report": bool(job.report_path and os.path.exists(job.report_path)),
        "token_usage": list(job.token_usage),
    }


_MEDIA_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "json": "application/json",
    "html": "text/html",
}
REPORTS_DIR = os.path.join(os.environ.get("QA_OUTPUT_DIR", "outputs"), "reports")


def _report_path(job_id: str, fmt: str) -> str:
    # Reports are named report_<job_id>.<fmt>; resolve straight from disk so
    # downloads work for past runs even after a server restart.
    safe = "".join(ch for ch in job_id if ch.isalnum() or ch == "-")
    return os.path.join(REPORTS_DIR, f"report_{safe}.{fmt}")


def _screenshots_zip_path(job_id: str) -> str:
    safe = "".join(ch for ch in job_id if ch.isalnum() or ch == "-")
    return os.path.join(REPORTS_DIR, f"report_{safe}_screenshots.zip")


# Extra downloadable artifacts: Playwright trace + run video.
_ARTIFACT_KINDS = {
    "trace": (".zip", "application/zip"),
    "video": (".webm", "video/webm"),
}


def _artifact_path(job_id: str, kind: str) -> str:
    safe = "".join(ch for ch in job_id if ch.isalnum() or ch == "-")
    ext = _ARTIFACT_KINDS[kind][0]
    return os.path.join(REPORTS_DIR, f"report_{safe}_{kind}{ext}")


def _storage_prefix(user_id: Optional[str], job_id: str) -> str:
    """Per-user Supabase Storage folder for a job: <uid>/<job_id>/."""
    return os.path.dirname(storage.object_path(user_id or "", job_id, "x")) + "/"


def _fetch_from_storage(
    job_id: str, filename: str, token: Optional[str]
) -> Optional[bytes]:
    """Pull a run artifact from Supabase Storage for the signed-in user."""
    if not (storage.configured() and token):
        return None
    user = _verify(token)
    uid = (user or {}).get("id")
    if not uid:
        return None
    return storage.download(token, storage.object_path(uid, job_id, filename))


def _artifacts(job_id: str, user: Optional[Dict[str, Any]]) -> tuple[List[str], bool]:
    """What's downloadable for a job: (report formats, has_screenshots).

    Local disk is the fast path (same machine/session). When nothing is on disk
    and Supabase Storage is configured, we consult the user's storage folder so
    past runs stay downloadable across restarts/machines. Returns empty when the
    artifacts truly no longer exist, so the UI never renders a dead link.
    """

    disk_fmts = [f for f in _MEDIA_TYPES if os.path.exists(_report_path(job_id, f))]
    disk_shots = os.path.exists(_screenshots_zip_path(job_id))
    if disk_fmts or disk_shots:
        return disk_fmts, disk_shots
    token = (user or {}).get("token")
    if not (storage.configured() and token):
        return disk_fmts, disk_shots
    names = storage.list_files(token, _storage_prefix((user or {}).get("id"), job_id))
    exts = {n.rsplit(".", 1)[-1].lower() for n in names if "." in n}
    fmts = [f for f in _MEDIA_TYPES if f in exts]
    shots = any(n.endswith("_screenshots.zip") for n in names)
    return fmts, shots


def _extra_artifacts(job_id: str, user: Optional[Dict[str, Any]]) -> List[str]:
    """Which extra artifacts (trace/video) are available for a job."""
    found = [k for k in _ARTIFACT_KINDS if os.path.exists(_artifact_path(job_id, k))]
    if found:
        return found
    token = (user or {}).get("token")
    if not (storage.configured() and token):
        return found
    names = storage.list_files(token, _storage_prefix((user or {}).get("id"), job_id))
    return [k for k in _ARTIFACT_KINDS if any(f"_{k}." in n for n in names)]


def _render_pdf(html_bytes: bytes, out_path: str) -> None:
    """Render a self-contained HTML report to PDF using headless Chromium
    (already installed for test execution — no extra dependency)."""
    import tempfile
    from playwright.sync_api import sync_playwright  # lazy import

    with tempfile.NamedTemporaryFile("wb", suffix=".html", delete=False) as tf:
        tf.write(html_bytes)
        tmp = tf.name
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto("file://" + tmp, wait_until="networkidle")
            page.pdf(
                path=out_path,
                format="A4",
                print_background=True,
                margin={
                    "top": "12mm",
                    "bottom": "12mm",
                    "left": "10mm",
                    "right": "10mm",
                },
            )
            browser.close()
    finally:
        try:
            os.unlink(tmp)
        except Exception:  # noqa: BLE001
            pass


def _serve_pdf(job_id: str, token: Optional[str]) -> Response:
    """On-demand PDF: reuse a cached PDF, else render it from the HTML report."""
    pdf_path = _report_path(job_id, "pdf")
    if os.path.exists(pdf_path):
        return FileResponse(
            pdf_path, filename=os.path.basename(pdf_path), media_type="application/pdf"
        )
    html_path = _report_path(job_id, "html")
    html_bytes: Optional[bytes] = None
    if os.path.exists(html_path):
        with open(html_path, "rb") as fh:
            html_bytes = fh.read()
    else:
        html_bytes = _fetch_from_storage(job_id, os.path.basename(html_path), token)
    if not html_bytes:
        raise HTTPException(
            status_code=404, detail="No HTML report available to convert to PDF."
        )
    os.makedirs(REPORTS_DIR, exist_ok=True)
    try:
        _render_pdf(html_bytes, pdf_path)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"Could not generate PDF: {exc}")
    return FileResponse(
        pdf_path, filename=os.path.basename(pdf_path), media_type="application/pdf"
    )


@router.get("/report/{job_id}")
def report(
    job_id: str,
    fmt: str = "xlsx",
    t: Optional[str] = None,
    authorization: Optional[str] = Header(None),
) -> Response:
    fmt = fmt.lower().lstrip(".")
    if fmt == "pdf":
        return _serve_pdf(job_id, t or _bearer(authorization))
    if fmt not in _MEDIA_TYPES:
        raise HTTPException(status_code=400, detail=f"Unsupported format: {fmt}")
    path = _report_path(job_id, fmt)
    if os.path.exists(path):
        return FileResponse(
            path, filename=os.path.basename(path), media_type=_MEDIA_TYPES[fmt]
        )
    data = _fetch_from_storage(
        job_id, os.path.basename(path), t or _bearer(authorization)
    )
    if data is not None:
        return Response(
            content=data,
            media_type=_MEDIA_TYPES[fmt],
            headers={
                "Content-Disposition": f'attachment; filename="{os.path.basename(path)}"'
            },
        )
    raise HTTPException(status_code=404, detail=f"Report not available in {fmt}")


@router.get("/screenshots/{job_id}")
def screenshots(
    job_id: str,
    t: Optional[str] = None,
    authorization: Optional[str] = Header(None),
) -> Response:
    """Download all screenshots for a run as a single ZIP."""

    path = _screenshots_zip_path(job_id)
    if os.path.exists(path):
        return FileResponse(
            path, filename=os.path.basename(path), media_type="application/zip"
        )
    data = _fetch_from_storage(
        job_id, os.path.basename(path), t or _bearer(authorization)
    )
    if data is not None:
        return Response(
            content=data,
            media_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="{os.path.basename(path)}"'
            },
        )
    raise HTTPException(status_code=404, detail="No screenshots for this run")


@router.get("/artifact/{job_id}/{kind}")
def artifact(
    job_id: str,
    kind: str,
    t: Optional[str] = None,
    authorization: Optional[str] = Header(None),
) -> Response:
    """Download an extra artifact (Playwright trace ZIP or run video)."""

    if kind not in _ARTIFACT_KINDS:
        raise HTTPException(status_code=400, detail=f"Unknown artifact: {kind}")
    media = _ARTIFACT_KINDS[kind][1]
    path = _artifact_path(job_id, kind)
    if os.path.exists(path):
        return FileResponse(path, filename=os.path.basename(path), media_type=media)
    data = _fetch_from_storage(
        job_id, os.path.basename(path), t or _bearer(authorization)
    )
    if data is not None:
        return Response(
            content=data,
            media_type=media,
            headers={
                "Content-Disposition": f'attachment; filename="{os.path.basename(path)}"'
            },
        )
    raise HTTPException(status_code=404, detail=f"No {kind} for this run")


@router.get("/reports/{job_id}")
def report_formats(
    job_id: str, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    """List which report formats are available for a job."""

    formats, has_shots = _artifacts(job_id, user)
    return {
        "job_id": job_id,
        "formats": formats,
        "has_screenshots": has_shots,
        "artifacts": _extra_artifacts(job_id, user),
    }


# ----------------------------------------------------------- shareable links
def _public_base(request_host: Optional[str]) -> str:
    return email_svc.base_url() or (request_host or "")


class ShareIn(BaseModel):
    job_id: str
    expires_in_days: Optional[int] = None


@router.post("/share")
def share_create(
    body: ShareIn, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    """Mint (or reuse) a public share link for a run's reports."""

    fmts, has_shots = _artifacts(body.job_id, user)
    if not fmts and not has_shots:
        raise HTTPException(
            status_code=404, detail="Nothing to share for this run yet."
        )
    passed, total = _run_stats(body.job_id, user)
    token = share_svc.find_for_job(body.job_id) or share_svc.create(
        body.job_id,
        user.get("id"),
        user.get("token") if sb.configured() else None,
        fmts,
        has_shots,
        body.expires_in_days,
        passed,
        total,
    )
    return {
        "token": token,
        "path": f"/shared/{token}",
        "formats": fmts,
        "has_screenshots": has_shots,
    }


def _run_stats(
    job_id: str, user: Dict[str, Any]
) -> tuple[Optional[int], Optional[int]]:
    """Resolve (passed, total) for a job from the live job or run history."""
    job = manager.get(job_id)
    if job and job.summary:
        return job.summary.get("passed"), job.summary.get("total")
    for r in _user_runs(user):
        if r.get("job_id") == job_id:
            return r.get("passed"), r.get("total")
    return None, None


def _badge_svg(label: str, message: str, color: str) -> str:
    """A minimal flat status badge (shields.io style), stdlib only."""

    def w(text: str) -> int:
        return int(len(text) * 6.5) + 20

    lw, mw = w(label), w(message)
    total = lw + mw
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{total}" height="20" role="img" aria-label="{label}: {message}">
  <linearGradient id="s" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" stop-opacity=".1"/><stop offset="1" stop-opacity=".1"/></linearGradient>
  <clipPath id="r"><rect width="{total}" height="20" rx="3" fill="#fff"/></clipPath>
  <g clip-path="url(#r)">
    <rect width="{lw}" height="20" fill="#555"/>
    <rect x="{lw}" width="{mw}" height="20" fill="{color}"/>
    <rect width="{total}" height="20" fill="url(#s)"/>
  </g>
  <g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">
    <text x="{lw / 2}" y="14">{label}</text>
    <text x="{lw + mw / 2}" y="14">{message}</text>
  </g>
</svg>"""


@router.get("/shared/{token}/badge.svg")
def shared_badge(token: str) -> Response:
    """Public status badge for a shared run (embed in a README)."""
    headers = {"Cache-Control": "no-cache, max-age=0"}
    rec = share_svc.get(token)
    if not rec:
        svg = _badge_svg("QA tests", "unavailable", "#9f9f9f")
        return Response(content=svg, media_type="image/svg+xml", headers=headers)
    passed, total = rec.get("passed"), rec.get("total")
    if total:
        color = "#4c1" if passed == total else ("#dfb317" if passed else "#e05d44")
        msg = f"{passed}/{total} passing"
    else:
        color, msg = "#007ec6", "report"
    return Response(
        content=_badge_svg("QA tests", msg, color),
        media_type="image/svg+xml",
        headers=headers,
    )


@router.delete("/share/{token}")
def share_revoke(
    token: str, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, str]:
    share_svc.revoke(token)
    return {"status": "ok"}


@router.get("/shared/{token}")
def shared_info(token: str) -> Dict[str, Any]:
    """Public: what's downloadable behind a share token (no auth required)."""

    rec = share_svc.get(token)
    if not rec:
        raise HTTPException(
            status_code=404, detail="This link is invalid or has expired."
        )
    job_id = rec["job_id"]
    fmts = [
        f for f in _MEDIA_TYPES if os.path.exists(_report_path(job_id, f))
    ] or rec.get("formats", [])
    return {
        "job_id": job_id,
        "formats": fmts,
        "has_screenshots": rec.get("has_screenshots", False),
    }


def _shared_bytes(
    rec: Dict[str, Any], filename: str, path_on_disk: str
) -> Optional[bytes]:
    if os.path.exists(path_on_disk):
        with open(path_on_disk, "rb") as fh:
            return fh.read()
    return _fetch_from_storage(rec["job_id"], filename, rec.get("owner_token"))


@router.get("/shared/{token}/report")
def shared_report(token: str, fmt: str = "xlsx") -> Response:
    rec = share_svc.get(token)
    if not rec:
        raise HTTPException(
            status_code=404, detail="This link is invalid or has expired."
        )
    fmt = fmt.lower().lstrip(".")
    if fmt == "pdf":
        return _serve_pdf(rec["job_id"], rec.get("owner_token"))
    if fmt not in _MEDIA_TYPES:
        raise HTTPException(status_code=400, detail=f"Unsupported format: {fmt}")
    path = _report_path(rec["job_id"], fmt)
    data = _shared_bytes(rec, os.path.basename(path), path)
    if data is None:
        raise HTTPException(status_code=404, detail=f"Report not available in {fmt}")
    return Response(
        content=data,
        media_type=_MEDIA_TYPES[fmt],
        headers={
            "Content-Disposition": f'attachment; filename="{os.path.basename(path)}"'
        },
    )


@router.get("/shared/{token}/screenshots")
def shared_screenshots(token: str) -> Response:
    rec = share_svc.get(token)
    if not rec:
        raise HTTPException(
            status_code=404, detail="This link is invalid or has expired."
        )
    path = _screenshots_zip_path(rec["job_id"])
    data = _shared_bytes(rec, os.path.basename(path), path)
    if data is None:
        raise HTTPException(status_code=404, detail="No screenshots for this run")
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{os.path.basename(path)}"'
        },
    )


# ------------------------------------------------------------------- email
class EmailIn(BaseModel):
    job_id: str
    to: str
    message: str = ""


@router.get("/email/status")
def email_status(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, bool]:
    return {"configured": email_svc.configured()}


@router.post("/email")
def email_report(
    body: EmailIn, request: Request, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    """Email a public share link for a run to a recipient."""

    if not email_svc.configured():
        raise HTTPException(
            status_code=400,
            detail="Email isn't configured on the server (set SMTP_* env vars).",
        )
    fmts, has_shots = _artifacts(body.job_id, user)
    if not fmts and not has_shots:
        raise HTTPException(
            status_code=404, detail="Nothing to email for this run yet."
        )
    token = share_svc.find_for_job(body.job_id) or share_svc.create(
        body.job_id,
        user.get("id"),
        user.get("token") if sb.configured() else None,
        fmts,
        has_shots,
    )
    base = _public_base(str(request.base_url).rstrip("/"))
    link = f"{base}/shared.html?t={token}" if base else f"/shared.html?t={token}"
    who = user.get("name") or user.get("email") or "A teammate"
    subject = "QA report shared with you"
    text = (
        f"{who} shared a QA test report with you.\n\n" f"{body.message}\n\n"
        if body.message
        else f"{who} shared a QA test report with you.\n\n"
    )
    text += f"View & download: {link}\n"
    html = (
        f"<p>{esc_html(who)} shared a QA test report with you.</p>"
        + (f"<p>{esc_html(body.message)}</p>" if body.message else "")
        + f'<p><a href="{link}">View &amp; download the report</a></p>'
    )
    ok, reason = email_svc.send(body.to, subject, text, html)
    if not ok:
        raise HTTPException(status_code=400, detail=reason)
    return {"status": "sent", "token": token, "link": link}


def esc_html(s: str) -> str:
    return (
        str(s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


@router.get("/history")
def history(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    """Run history for the Reports page (most recent first).

    With Supabase configured, each user sees only their own runs (RLS-enforced);
    otherwise it reads the shared local history file.
    """

    if sb.configured():
        runs = sb.list_runs(user.get("token"))
    else:
        from backend.services.job_manager import read_history

        runs = read_history(_user_scope(user))
    for r in runs:  # annotate with what's actually downloadable (disk or storage)
        fmts, has_shots = _artifacts(r.get("job_id", ""), user)
        r["available_formats"] = fmts
        r["has_screenshots"] = has_shots
        r["artifacts"] = _extra_artifacts(r.get("job_id", ""), user)
    return {"runs": runs}


@router.get("/runs/{left_id}/compare/{right_id}")
def compare_runs(
    left_id: str, right_id: str, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    """Compare two historical runs by pass rate, status counts, and token usage."""

    if sb.configured():
        runs = sb.list_runs(user.get("token"))
    else:
        from backend.services.job_manager import read_history

        runs = read_history(_user_scope(user))
    by_id = {r.get("job_id"): r for r in runs if r.get("job_id")}
    left = by_id.get(left_id)
    right = by_id.get(right_id)
    if not left or not right:
        raise HTTPException(
            status_code=404, detail="Run comparison unavailable for the selected jobs."
        )
    from backend.services.job_manager import summarize_run_comparison

    return summarize_run_comparison(left, right)


# ----------------------------------------------------------- saved credentials
class CredEnvIn(BaseModel):
    name: str = "default"
    role: str = "user"
    base_url: str = ""
    username: str = ""
    password: str = ""


class CredentialsIn(BaseModel):
    environments: List[CredEnvIn] = []


@router.get("/credentials")
def credentials_list(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    """List the signed-in user's saved environment credentials (owner-only).

    Passwords are decrypted server-side and returned only to their owner over the
    authenticated channel, so they can be loaded straight back into a run.
    """

    if not sb.configured():
        from backend.services import local_store

        return {
            "credentials": local_store.list_credentials(_user_scope(user)),
            "supported": True,
        }
    rows = sb.list_credentials(user.get("token"))
    creds = [
        {
            "id": r.get("id"),
            "name": r.get("name"),
            "role": r.get("role"),
            "base_url": r.get("base_url"),
            "username": r.get("username"),
            "password": crypto.decrypt(r.get("password_enc") or ""),
            "created_at": r.get("created_at"),
        }
        for r in rows
    ]
    return {"credentials": creds, "supported": True}


@router.post("/credentials")
def credentials_save(
    body: CredentialsIn, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    """Save environment credentials for the signed-in user (passwords encrypted)."""

    if not sb.configured():
        from backend.services import local_store

        if not crypto.available():
            raise HTTPException(
                status_code=400,
                detail="Server encryption is unavailable. Install the 'cryptography' package to save credentials.",
            )
        records: List[Dict[str, Any]] = []
        for e in body.environments:
            if not (e.base_url or e.name):
                continue
            records.append(
                {
                    "name": e.name or "default",
                    "role": e.role or "user",
                    "base_url": e.base_url or "",
                    "username": e.username or "",
                    "password_enc": crypto.encrypt(e.password or ""),
                }
            )
        if not records:
            raise HTTPException(
                status_code=400, detail="Nothing to save - add an environment first."
            )
        if not local_store.save_credentials(_user_scope(user), records):
            raise HTTPException(
                status_code=400, detail="Could not save credentials. Please try again."
            )
        return {"saved": len(records)}
    records: List[Dict[str, Any]] = []
    for e in body.environments:
        if not (e.base_url or e.name):
            continue
        records.append(
            {
                "name": e.name or "default",
                "role": e.role or "user",
                "base_url": e.base_url or "",
                "username": e.username or "",
                "password_enc": crypto.encrypt(e.password or ""),
            }
        )
    if not records:
        raise HTTPException(
            status_code=400, detail="Nothing to save - add an environment first."
        )
    if not sb.insert_credentials(user.get("token"), records):
        raise HTTPException(
            status_code=400, detail="Could not save credentials. Please try again."
        )
    return {"saved": len(records)}


@router.delete("/credentials/{cred_id}")
def credentials_delete(
    cred_id: str, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, str]:
    if not sb.configured():
        from backend.services import local_store

        local_store.delete_credential(_user_scope(user), cred_id)
        return {"status": "ok"}
    sb.delete_credential(user.get("token"), cred_id)
    return {"status": "ok"}


# ---------------------------------------------------------- saved test suites
class SuiteIn(BaseModel):
    name: str
    config: Dict[str, Any] = {}


@router.get("/suites")
def suites_list(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    """List the signed-in user's saved test suites (re-runnable configs)."""
    return {"suites": suites_svc.list_suites(user.get("token"), _user_scope(user))}


@router.post("/suites")
def suites_save(
    body: SuiteIn, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name the suite first.")
    if not _user_scope(user):
        raise HTTPException(status_code=400, detail="Sign in first.")
    rec = suites_svc.save_suite(
        user.get("token"), _user_scope(user), name, body.config or {}
    )
    if not rec:
        raise HTTPException(
            status_code=400, detail="Could not save the suite. Please try again."
        )
    return {"saved": True, "suite": rec}


@router.delete("/suites/{suite_id}")
def suites_delete(
    suite_id: str, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, str]:
    suites_svc.delete_suite(user.get("token"), _user_scope(user), suite_id)
    return {"status": "ok"}


# ------------------------------------------------------------------- trends
def _user_runs(user: Dict[str, Any]) -> List[Dict[str, Any]]:
    if sb.configured():
        return sb.list_runs(user.get("token"))
    from backend.services.job_manager import read_history

    return read_history(_user_scope(user))


@router.get("/trends")
def trends(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    """Quality over time: pass-rate series, totals, and flaky-test detection.

    Flaky detection needs per-test verdict snapshots (stored locally as
    `verdicts_min`); it degrades to an empty list when those aren't available.
    """

    runs = [r for r in _user_runs(user) if not r.get("error")]
    runs = sorted(runs, key=lambda r: r.get("created_at", 0))

    def _counts(r: Dict[str, Any]) -> tuple:
        """Return (passed, failed, blocked, total) for a run.

        Prefer the per-test snapshot when present (accurate split of FAIL vs
        BLOCKED); otherwise derive from the passed/total summary.
        """
        vmin = r.get("verdicts_min") or []
        passed = int(r.get("passed", 0) or 0)
        total = int(r.get("total", 0) or 0)
        if vmin:
            failed = sum(1 for v in vmin if v.get("status") == "FAIL")
            blocked = sum(1 for v in vmin if v.get("status") == "BLOCKED")
        else:
            failed = max(total - passed, 0)
            blocked = 0
        return passed, failed, blocked, total

    series: List[Dict[str, Any]] = []
    for r in runs:
        passed, failed, blocked, total = _counts(r)
        duration = None
        if r.get("finished_at") and r.get("created_at"):
            duration = round(
                max(float(r["finished_at"]) - float(r["created_at"]), 0), 1
            )
        series.append(
            {
                "job_id": r.get("job_id"),
                "run_name": r.get("run_name"),
                "at": r.get("created_at"),
                "passed": passed,
                "failed": failed,
                "blocked": blocked,
                "total": total,
                "rate": round(100 * (passed / total), 1) if total else 0,
                "mode": r.get("mode") or "run",
                "duration": duration,
                "tokens": int(r.get("token_total", 0) or 0),
                "simulate": bool(r.get("simulate")),
            }
        )

    total_runs = len(series)
    rates = [s["rate"] for s in series]
    avg_rate = round(sum(rates) / total_runs, 1) if total_runs else 0
    last_rate = series[-1]["rate"] if series else 0
    prev_rate = series[-2]["rate"] if total_runs > 1 else last_rate
    last_delta = round(last_rate - prev_rate, 1)

    # Aggregate status + mode + severity across the recorded runs.
    total_tests = sum(s["total"] for s in series)
    total_passed = sum(s["passed"] for s in series)
    total_failed = sum(s["failed"] for s in series)
    total_blocked = sum(s["blocked"] for s in series)
    total_tokens = sum(s["tokens"] for s in series)
    durations = [s["duration"] for s in series if s["duration"] is not None]
    avg_duration = round(sum(durations) / len(durations), 1) if durations else 0

    by_mode: Dict[str, int] = {}
    for s in series:
        by_mode[s["mode"]] = by_mode.get(s["mode"], 0) + 1

    severity: Dict[str, int] = {}
    fail_counts: Dict[str, Dict[str, Any]] = {}
    history: Dict[str, set] = {}
    for r in runs:
        for v in r.get("verdicts_min", []) or []:
            tid, st = v.get("id"), v.get("status")
            if not tid or not st:
                continue
            history.setdefault(tid, set()).add(st)
            if st in ("FAIL", "BLOCKED"):
                sev = v.get("severity")
                if sev and sev not in ("None", "none", ""):
                    severity[sev] = severity.get(sev, 0) + 1
                ent = fail_counts.setdefault(tid, {"id": tid, "fails": 0})
                ent["fails"] += 1

    flaky = sorted(
        tid
        for tid, sts in history.items()
        if "PASS" in sts and ("FAIL" in sts or "BLOCKED" in sts)
    )
    top_failing = sorted(fail_counts.values(), key=lambda x: -x["fails"])[:10]

    return {
        "series": series,
        "total_runs": total_runs,
        "avg_rate": avg_rate,
        "last_rate": last_rate,
        "last_delta": last_delta,
        "best_rate": max(rates) if rates else 0,
        "worst_rate": min(rates) if rates else 0,
        "total_tests": total_tests,
        "total_passed": total_passed,
        "total_failed": total_failed,
        "total_blocked": total_blocked,
        "avg_duration": avg_duration,
        "total_tokens": total_tokens,
        "by_mode": by_mode,
        "severity": severity,
        "top_failing": top_failing,
        "flaky": flaky[:50],
        "flaky_count": len(flaky),
    }


# ---------------------------------------------------------------- schedules
class ScheduleIn(BaseModel):
    name: str = "Scheduled run"
    interval_minutes: int = 1440
    request: Dict[str, Any] = {}


@router.get("/schedules")
def schedules_list(user: Dict[str, Any] = Depends(require_user)) -> Dict[str, Any]:
    return {"schedules": sched.list_for(user.get("id")), "enabled": sched.enabled()}


@router.post("/schedules")
def schedules_create(
    body: ScheduleIn, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, Any]:
    interval = max(5, int(body.interval_minutes or 1440))
    sid = sched.create(
        owner_id=user.get("id"),
        owner_token=user.get("token") if sb.configured() else None,
        name=body.name or "Scheduled run",
        interval_minutes=interval,
        request=body.request or {},
    )
    return {"id": sid}


@router.delete("/schedules/{sid}")
def schedules_delete(
    sid: str, user: Dict[str, Any] = Depends(require_user)
) -> Dict[str, str]:
    sched.delete(sid, user.get("id"))
    return {"status": "ok"}
