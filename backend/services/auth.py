"""Lightweight authentication for the QA Copilot web app.

Users are stored in a JSON file with PBKDF2-hashed passwords (stdlib only), and
sessions are in-memory bearer tokens. This is intentionally simple - suitable for
a single-process demo app; swap for a real identity provider / DB in production.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from typing import Dict, Optional

USERS_PATH = os.environ.get("QA_USERS_PATH", "outputs/users.json")
SESSIONS_PATH = os.environ.get("QA_SESSIONS_PATH", "outputs/sessions.json")
_ITERATIONS = 200_000

_lock = threading.Lock()
_tokens: Dict[str, Dict[str, str]] = {}  # token -> {email, name, id}


class AuthError(Exception):
    """Raised for any signup/login failure (safe to show to the user)."""


def _load() -> Dict[str, dict]:
    if os.path.exists(USERS_PATH):
        try:
            with open(USERS_PATH, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _save(users: Dict[str, dict]) -> None:
    os.makedirs(os.path.dirname(USERS_PATH) or ".", exist_ok=True)
    with open(USERS_PATH, "w", encoding="utf-8") as fh:
        json.dump(users, fh, indent=2)


def _session_load() -> Dict[str, Dict[str, str]]:
    if os.path.exists(SESSIONS_PATH):
        try:
            with open(SESSIONS_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
                return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _session_save(data: Dict[str, Dict[str, str]]) -> None:
    os.makedirs(os.path.dirname(SESSIONS_PATH) or ".", exist_ok=True)
    with open(SESSIONS_PATH, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)


def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), bytes.fromhex(salt), _ITERATIONS
    ).hex()


def _issue(email: str, name: str) -> Dict[str, str]:
    token = secrets.token_urlsafe(24)
    user_id = email
    session = {"email": email, "name": name, "id": user_id}
    _tokens[token] = session
    persisted = _session_load()
    persisted[token] = session
    _session_save(persisted)
    return {"token": token, "name": name, "email": email, "id": user_id}


def signup(name: str, email: str, password: str) -> Dict[str, str]:
    email = (email or "").strip().lower()
    name = (name or "").strip()
    if not email or "@" not in email:
        raise AuthError("Please enter a valid email address")
    if len(password or "") < 6:
        raise AuthError("Password must be at least 6 characters")
    with _lock:
        users = _load()
        if email in users:
            raise AuthError("An account with this email already exists")
        salt = secrets.token_hex(16)
        users[email] = {
            "name": name or email.split("@")[0],
            "salt": salt,
            "hash": _hash(password, salt),
            "created": time.time(),
        }
        _save(users)
        display = users[email]["name"]
    return _issue(email, display)


def login(email: str, password: str) -> Dict[str, str]:
    email = (email or "").strip().lower()
    with _lock:
        users = _load()
        user = users.get(email)
        valid = bool(user) and hmac.compare_digest(
            user["hash"], _hash(password or "", user["salt"])
        )
    if not valid:
        raise AuthError("Invalid email or password")
    return _issue(email, user["name"])


def verify(token: Optional[str]) -> Optional[Dict[str, str]]:
    if not token:
        return None
    session = _tokens.get(token)
    if session:
        return session
    persisted = _session_load().get(token)
    if persisted:
        _tokens[token] = persisted
    return persisted


def logout(token: Optional[str]) -> None:
    if token:
        _tokens.pop(token, None)
        persisted = _session_load()
        if token in persisted:
            persisted.pop(token, None)
            _session_save(persisted)
