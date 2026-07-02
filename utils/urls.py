"""URL helpers.

The #1 cause of BLOCKED tests is a base URL without a scheme (e.g.
"devadmin.pitchster.ai"), which Playwright rejects as an invalid URL. These
helpers make navigation robust: they guarantee a scheme and resolve relative
paths / bare domains against the environment base URL.
"""

from __future__ import annotations


def ensure_scheme(url: str) -> str:
    """Return the URL with an https:// scheme if none is present."""

    url = (url or "").strip()
    if not url:
        return ""
    if url.startswith(("http://", "https://")):
        return url
    return "https://" + url.lstrip("/")


def absolute_url(target: str, base_url: str) -> str:
    """Resolve a navigation target against a base URL.

    - full URL (http/https)        -> used as-is
    - path ("/login")              -> joined onto the base
    - bare domain ("site.com")     -> gets an https:// scheme
    - empty                        -> the base URL
    """

    base = ensure_scheme(base_url)
    t = (target or "").strip()
    if not t:
        return base
    if t.startswith(("http://", "https://")):
        return t
    if t.startswith("/"):
        return base.rstrip("/") + t
    first = t.split("/", 1)[0]
    if "." in first and " " not in first:  # looks like a domain, not a path word
        return ensure_scheme(t)
    return (base.rstrip("/") + "/" + t) if base else ensure_scheme(t)
