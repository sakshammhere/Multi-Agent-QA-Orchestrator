"""Email delivery for report links (SMTP, stdlib only).

Configuration (env):
    SMTP_HOST, SMTP_PORT (default 587), SMTP_USER, SMTP_PASSWORD
    SMTP_FROM            from-address (defaults to SMTP_USER)
    SMTP_STARTTLS        "true" (default) to upgrade the connection
    SMTP_SSL             "true" to use implicit SSL (port 465)
    APP_BASE_URL         public base URL used to build share links

When SMTP isn't configured, send() returns (False, reason) so the API can tell
the user to set it up rather than silently failing.
"""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage
from typing import Tuple


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() not in ("0", "false", "no", "off", "")


def configured() -> bool:
    return bool(
        os.environ.get("SMTP_HOST")
        and os.environ.get("SMTP_FROM", os.environ.get("SMTP_USER"))
    )


def base_url() -> str:
    return (os.environ.get("APP_BASE_URL", "") or "").rstrip("/")


def send(
    to_addr: str, subject: str, body_text: str, body_html: str = ""
) -> Tuple[bool, str]:
    if not configured():
        return (
            False,
            "Email isn't configured on the server (set SMTP_HOST, SMTP_FROM, credentials).",
        )
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ.get("SMTP_USER", "")
    password = os.environ.get("SMTP_PASSWORD", "")
    sender = os.environ.get("SMTP_FROM", user)

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to_addr
    msg.set_content(body_text)
    if body_html:
        msg.add_alternative(body_html, subtype="html")

    try:
        if _bool("SMTP_SSL", False):
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(host, port, context=ctx, timeout=20) as srv:
                if user:
                    srv.login(user, password)
                srv.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=20) as srv:
                if _bool("SMTP_STARTTLS", True):
                    srv.starttls(context=ssl.create_default_context())
                if user:
                    srv.login(user, password)
                srv.send_message(msg)
        return True, "sent"
    except Exception as exc:  # noqa: BLE001
        return False, f"Email failed: {exc}"
