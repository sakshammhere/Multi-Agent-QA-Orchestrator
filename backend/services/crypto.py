"""Symmetric encryption for at-rest secrets (target-site credentials).

The passwords users enter for the sites they test are encrypted with a
server-held key BEFORE being stored in Supabase, so a database dump / dashboard
viewer never exposes them in plaintext. Decryption happens server-side and the
plaintext is only ever returned to the authenticated owner over HTTPS.

Key resolution order:
    1. QA_ENCRYPTION_KEY env var (a urlsafe-base64 Fernet key) - use this in prod.
    2. A key file (default outputs/.enc_key) auto-generated on first use so the
       feature works out of the box in local dev.

Requires the `cryptography` package. If it is not installed, `available()`
returns False and the credentials feature degrades gracefully (the API tells the
user to install it) instead of crashing.
"""

from __future__ import annotations

import os
from typing import Optional

_KEY_FILE = os.environ.get("QA_ENCRYPTION_KEY_FILE", "outputs/.enc_key")


def _load_key() -> Optional[bytes]:
    env = (os.environ.get("QA_ENCRYPTION_KEY", "") or "").strip()
    if env:
        return env.encode("utf-8")
    try:
        if os.path.exists(_KEY_FILE):
            with open(_KEY_FILE, "rb") as fh:
                data = fh.read().strip()
                return data or None
    except Exception:  # noqa: BLE001
        pass
    return None


def _ensure_key() -> Optional[bytes]:
    key = _load_key()
    if key:
        return key
    try:
        from cryptography.fernet import Fernet
    except Exception:  # noqa: BLE001 - cryptography not installed
        return None
    key = Fernet.generate_key()
    try:
        os.makedirs(os.path.dirname(_KEY_FILE) or ".", exist_ok=True)
        with open(_KEY_FILE, "wb") as fh:
            fh.write(key)
        try:
            os.chmod(_KEY_FILE, 0o600)
        except Exception:  # noqa: BLE001 - chmod may be unsupported (e.g. Windows)
            pass
    except Exception:  # noqa: BLE001 - couldn't persist; still usable this process
        pass
    return key


def available() -> bool:
    """True if encryption can be performed (library present + key obtainable)."""

    try:
        from cryptography.fernet import Fernet  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return _ensure_key() is not None


def encrypt(plaintext: str) -> str:
    if not plaintext:
        return ""
    from cryptography.fernet import Fernet

    key = _ensure_key()
    if not key:
        raise RuntimeError("No encryption key available")
    return Fernet(key).encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        from cryptography.fernet import Fernet

        key = _ensure_key()
        if not key:
            return ""
        return Fernet(key).decrypt(token.encode("ascii")).decode("utf-8")
    except (
        Exception
    ):  # noqa: BLE001 - wrong key / corrupt data -> don't leak, don't crash
        return ""
