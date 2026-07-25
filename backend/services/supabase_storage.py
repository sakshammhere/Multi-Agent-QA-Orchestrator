"""Per-user file storage backed by Supabase Storage.

Uploads run artifacts (reports, screenshots, uploaded intake docs) to a private
bucket under a per-user folder: <user_id>/<job_id>/<filename>. Storage RLS
policies guarantee each user can only touch their own folder. Downloads are
proxied through the backend using the user's JWT, so nothing is ever public.

Uses only the stdlib (urllib) - no Supabase SDK. When Supabase isn't configured
it becomes a no-op (returns False/None), so the app still works with local-disk
artifacts only.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import List, Optional

SUPABASE_URL = (os.environ.get("SUPABASE_URL", "") or "").rstrip("/")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "") or ""
BUCKET = os.environ.get("SUPABASE_STORAGE_BUCKET", "qa-files")


def configured() -> bool:
    return bool(SUPABASE_URL and SUPABASE_ANON_KEY)


def object_path(user_id: str, job_id: str, filename: str) -> str:
    """Build the per-user object path: <user_id>/<job_id>/<filename>."""
    uid = "".join(ch for ch in str(user_id or "") if ch.isalnum() or ch == "-")
    jid = "".join(ch for ch in str(job_id or "") if ch.isalnum() or ch == "-")
    return f"{uid}/{jid}/{os.path.basename(filename)}"


def _headers(token: str, extra: Optional[dict] = None) -> dict:
    h = {
        "apikey": SUPABASE_ANON_KEY,
        "Authorization": f"Bearer {token or SUPABASE_ANON_KEY}",
    }
    if extra:
        h.update(extra)
    return h


def upload(
    token: str, path: str, data: bytes, content_type: str = "application/octet-stream"
) -> bool:
    """Upload (upsert) bytes to bucket/path as the signed-in user."""
    if not configured() or not token:
        return False
    url = f"{SUPABASE_URL}/storage/v1/object/{BUCKET}/{path}"
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers=_headers(token, {"Content-Type": content_type, "x-upsert": "true"}),
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return 200 <= resp.status < 300
    except urllib.error.HTTPError as exc:
        print(f"[storage] upload failed ({exc.code}): {path}")
        return False
    except Exception as exc:  # noqa: BLE001
        print(f"[storage] upload error: {exc}")
        return False


def upload_file(
    token: str,
    path: str,
    local_path: str,
    content_type: str = "application/octet-stream",
) -> bool:
    """Read a local file and upload it."""
    try:
        with open(local_path, "rb") as fh:
            data = fh.read()
    except Exception:  # noqa: BLE001
        return False
    return upload(token, path, data, content_type)


def list_files(token: str, prefix: str) -> List[str]:
    """Return object names under a bucket prefix (best-effort, RLS enforced).

    Names are relative to the prefix folder (e.g. ``report_<job>.xlsx``). Returns
    an empty list when storage is not configured or the request fails, so callers
    can safely treat it as "nothing available".
    """
    if not configured() or not token:
        return []
    url = f"{SUPABASE_URL}/storage/v1/object/list/{BUCKET}"
    body = json.dumps(
        {
            "prefix": prefix,
            "limit": 100,
            "offset": 0,
            "sortBy": {"column": "name", "order": "asc"},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers=_headers(token, {"Content-Type": "application/json"}),
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            items = json.loads(resp.read().decode("utf-8"))
        return [
            it.get("name", "")
            for it in items
            if isinstance(it, dict) and it.get("name")
        ]
    except urllib.error.HTTPError as exc:
        print(f"[storage] list failed ({exc.code}): {prefix}")
        return []
    except Exception as exc:  # noqa: BLE001
        print(f"[storage] list error: {exc}")
        return []


def download(token: str, path: str) -> Optional[bytes]:
    """Fetch bytes for bucket/path as the signed-in user (RLS enforced)."""
    if not configured() or not token:
        return None
    url = f"{SUPABASE_URL}/storage/v1/object/authenticated/{BUCKET}/{path}"
    req = urllib.request.Request(url, method="GET", headers=_headers(token))
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        print(f"[storage] download failed ({exc.code}): {path}")
        return None
    except Exception as exc:  # noqa: BLE001
        print(f"[storage] download error: {exc}")
        return None
