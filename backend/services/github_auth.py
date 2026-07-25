"""GitHub connection for reading repositories (public + private).

Two ways to connect, in priority order:

1. Personal Access Token (PAT) — works for EVERYONE with no server setup. The
   user pastes a token from github.com/settings/tokens; we validate it against
   GET /user and store it (encrypted at rest, keyed by the signed-in user id).
   This is the default and needs no GitHub OAuth app.

2. OAuth "Sign in with GitHub" — only available when the server admin has set
   GITHUB_OAUTH_CLIENT_ID / GITHUB_OAUTH_CLIENT_SECRET. Standard web flow proxied
   by our backend so the browser never sees the secret.

Connected tokens unlock private repos AND raise the API rate limit from 60/hour
(anonymous) to 5,000/hour, which also prevents public repos from being
mis-reported as private when the anonymous quota runs out.

Config (env / .env), all optional:
    GITHUB_OAUTH_CLIENT_ID / GITHUB_OAUTH_CLIENT_SECRET
    GITHUB_OAUTH_CALLBACK   (default http://127.0.0.1:8090/api/auth/github/callback)
    GITHUB_OAUTH_SCOPE      (default "repo")
"""

from __future__ import annotations

import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from backend.services import crypto
from backend.services import supabase_auth as sb

_API = "https://api.github.com"
_AUTHORIZE = "https://github.com/login/oauth/authorize"
_TOKEN = "https://github.com/login/oauth/access_token"

CLIENT_ID = os.environ.get("GITHUB_OAUTH_CLIENT_ID", "").strip()
CLIENT_SECRET = os.environ.get("GITHUB_OAUTH_CLIENT_SECRET", "").strip()
CALLBACK_URL = os.environ.get(
    "GITHUB_OAUTH_CALLBACK", "http://127.0.0.1:8090/api/auth/github/callback"
).strip()
SCOPE = os.environ.get("GITHUB_OAUTH_SCOPE", "repo").strip()

_TOKENS_PATH = os.environ.get(
    "QA_GITHUB_TOKENS_PATH",
    os.path.join(os.environ.get("QA_OUTPUT_DIR", "outputs"), ".github_tokens.json"),
)

# In-memory caches. uid -> github token; state -> (uid, created_at).
_tokens: Dict[str, str] = {}
_states: Dict[str, Tuple[str, float]] = {}
_STATE_TTL = 600  # seconds
_loaded = False


# ------------------------------------------------------------- persistence
def _load() -> None:
    """Load persisted tokens once from local file (decrypting each)."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        if os.path.exists(_TOKENS_PATH):
            with open(_TOKENS_PATH, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            for uid, enc in (raw or {}).items():
                tok = crypto.decrypt(enc) if crypto.available() else enc
                if tok:
                    _tokens[uid] = tok
    except Exception as exc:  # noqa: BLE001
        print(f"[github] could not load stored tokens: {exc}")


def _persist() -> None:
    """Persist the in-memory token cache to the local file."""
    try:
        os.makedirs(os.path.dirname(_TOKENS_PATH) or ".", exist_ok=True)
        out = {}
        for uid, tok in _tokens.items():
            out[uid] = crypto.encrypt(tok) if crypto.available() else tok
        with open(_TOKENS_PATH, "w", encoding="utf-8") as fh:
            json.dump(out, fh)
        try:
            os.chmod(_TOKENS_PATH, 0o600)
        except Exception:  # noqa: BLE001
            pass
    except Exception as exc:  # noqa: BLE001
        print(f"[github] could not persist tokens: {exc}")


def _load_from_supabase(user_token: str, uid: str) -> Optional[str]:
    """Try to load the GitHub token for this user from Supabase."""
    if not user_token or not uid or not sb.configured():
        return None
    try:
        enc = sb.get_github_token(user_token, uid)
        if enc:
            return crypto.decrypt(enc) if crypto.available() else enc
    except Exception as exc:  # noqa: BLE001
        print(f"[github] supabase load failed: {exc}")
    return None


def _persist_to_supabase(user_token: str, uid: str, github_token: str) -> bool:
    """Store the GitHub token for this user in Supabase (encrypted)."""
    if not user_token or not uid or not sb.configured():
        return False
    try:
        enc = crypto.encrypt(github_token) if crypto.available() else github_token
        return sb.upsert_github_token(user_token, uid, enc)
    except Exception as exc:  # noqa: BLE001
        print(f"[github] supabase persist failed: {exc}")
    return False


# ------------------------------------------------------------- capabilities
def oauth_configured() -> bool:
    return bool(CLIENT_ID and CLIENT_SECRET)


# Kept for backward compatibility with existing callers.
def configured() -> bool:
    return oauth_configured()


def pat_supported() -> bool:
    """Token-based connect is always available (no server setup needed)."""
    return True


def has_token(uid: Optional[str], user_token: Optional[str] = None) -> bool:
    """Check whether this user has a GitHub token (Supabase-first)."""
    if user_token and uid:
        tok = _load_from_supabase(user_token, uid)
        if tok:
            _tokens[uid] = tok  # warm local cache
            return True
    _load()
    return bool(uid and _tokens.get(uid))


def get_token(uid: Optional[str], user_token: Optional[str] = None) -> Optional[str]:
    """Return the GitHub token for this user (Supabase-first)."""
    if user_token and uid:
        tok = _load_from_supabase(user_token, uid)
        if tok:
            _tokens[uid] = tok  # warm local cache
            return tok
    _load()
    return _tokens.get(uid or "")


def clear_token(uid: Optional[str], user_token: Optional[str] = None) -> None:
    """Remove the GitHub token from both Supabase and local storage."""
    if user_token and uid and sb.configured():
        try:
            sb.upsert_github_token(user_token, uid, "")
        except Exception as exc:  # noqa: BLE001
            print(f"[github] supabase clear failed: {exc}")
    _load()
    if _tokens.pop(uid or "", None) is not None:
        _persist()


# ---------------------------------------------------------------- GitHub API
def _api_get(path: str, token: str, accept: str = "application/vnd.github+json") -> Any:
    req = urllib.request.Request(_API + path)
    req.add_header("Accept", accept)
    req.add_header("User-Agent", "qa-orchestrator")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310
        return json.loads(resp.read().decode("utf-8"))


def github_user(token: str) -> Optional[Dict[str, Any]]:
    """Validate a token and return the GitHub account, or None if invalid."""
    if not token:
        return None
    try:
        u = _api_get("/user", token)
        return {
            "login": u.get("login"),
            "name": u.get("name"),
            "avatar": u.get("avatar_url"),
        }
    except Exception as exc:  # noqa: BLE001
        print(f"[github] token validation failed: {exc}")
        return None


def set_token(
    uid: str, token: str, user_token: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    """Validate + store a Personal Access Token. Returns the GitHub account.

    Stores to Supabase first (if available) then the local file.
    """
    token = (token or "").strip()
    if not uid or not token:
        return None
    acct = github_user(token)
    if not acct:
        return None
    _load()
    _tokens[uid] = token
    _persist()
    if user_token:
        _persist_to_supabase(user_token, uid, token)
    return acct


def account(
    uid: Optional[str], user_token: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    tok = get_token(uid, user_token)
    return github_user(tok) if tok else None


def list_repos(
    uid: Optional[str], limit: int = 100, user_token: Optional[str] = None
) -> List[Dict[str, Any]]:
    """List the connected user's repositories (most recently pushed first)."""
    tok = get_token(uid, user_token)
    if not tok:
        return []
    try:
        data = _api_get(
            f"/user/repos?per_page={min(limit, 100)}&sort=pushed&affiliation=owner,collaborator,organization_member",
            tok,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"[github] list repos failed: {exc}")
        return []
    repos = []
    for r in data or []:
        if not isinstance(r, dict):
            continue
        repos.append(
            {
                "full_name": r.get("full_name"),
                "html_url": r.get("html_url"),
                "private": bool(r.get("private")),
                "description": r.get("description") or "",
                "language": r.get("language") or "",
            }
        )
    return repos


# ------------------------------------------------------------------ OAuth
def _prune_states(now: float) -> None:
    for s in [s for s, (_, ts) in _states.items() if now - ts > _STATE_TTL]:
        _states.pop(s, None)


def start_authorization(uid: str) -> str:
    now = time.time()
    _prune_states(now)
    state = secrets.token_urlsafe(24)
    _states[state] = (uid, now)
    params = {
        "client_id": CLIENT_ID,
        "redirect_uri": CALLBACK_URL,
        "scope": SCOPE,
        "state": state,
        "allow_signup": "false",
    }
    return f"{_AUTHORIZE}?{urllib.parse.urlencode(params)}"


def complete_authorization(code: str, state: str) -> Optional[str]:
    entry = _states.pop(state or "", None)
    if not entry:
        return None
    uid, ts = entry
    if time.time() - ts > _STATE_TTL:
        return None
    body = urllib.parse.urlencode(
        {
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "code": code,
            "redirect_uri": CALLBACK_URL,
            "state": state,
        }
    ).encode("utf-8")
    req = urllib.request.Request(_TOKEN, data=body, method="POST")
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", "qa-orchestrator")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        print(f"[github] token exchange failed: {exc}")
        return None
    token = data.get("access_token")
    if not token:
        print(
            f"[github] token exchange returned no token: {data.get('error_description') or data}"
        )
        return None
    _load()
    _tokens[uid] = token
    _persist()
    return uid
