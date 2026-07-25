"""Understand a web app's modules from a GitHub repository.

Fetches the repo README (the functional overview) plus the top-level file/folder
names (a proxy for modules), and returns a plain-text "plan" the Document
Understanding agent can turn into scenarios. Uses only the stdlib (urllib) so no
extra dependency; works for public repos without a token, and uses a per-user
OAuth token (or GITHUB_TOKEN) for private repos / higher rate limits.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

_API = "https://api.github.com"


def parse_repo(url: str) -> Optional[Tuple[str, str]]:
    """Extract (owner, repo) from a GitHub URL or 'owner/repo' string."""

    url = url.strip()
    m = re.search(r"github\.com[/:]([^/]+)/([^/#?]+)", url)
    if m:
        owner, repo = m.group(1), m.group(2)
    elif "/" in url and " " not in url:
        owner, repo = url.split("/", 1)
    else:
        return None
    return owner, repo.removesuffix(".git")


def _auth_token(token: Optional[str] = None) -> str:
    return (token or os.environ.get("GITHUB_TOKEN", "") or "").strip()


def _get(
    path: str, accept: str = "application/vnd.github+json", token: Optional[str] = None
) -> bytes:
    req = urllib.request.Request(_API + path)
    req.add_header("Accept", accept)
    req.add_header("User-Agent", "qa-orchestrator")
    tok = _auth_token(token)
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 - trusted host
        return resp.read()


def repo_status(url: str, token: Optional[str] = None) -> Dict[str, Any]:
    """Probe a repo's accessibility WITHOUT fetching its content.

    Returns a dict:
      valid_url:  the URL parsed into owner/repo
      accessible: we can read the repo with the given token (or anonymously)
      private:    True/False when known, else None
      needs_auth: repo appears private/hidden and we couldn't read it
      reason:     short human-readable status
    """

    parsed = parse_repo(url)
    if not parsed:
        return {
            "valid_url": False,
            "accessible": False,
            "private": None,
            "needs_auth": False,
            "reason": "Not a valid GitHub repo URL.",
        }
    owner, repo = parsed
    try:
        data = json.loads(_get(f"/repos/{owner}/{repo}", token=token).decode("utf-8"))
        private = bool(data.get("private"))
        return {
            "valid_url": True,
            "accessible": True,
            "private": private,
            "needs_auth": False,
            "owner": owner,
            "repo": repo,
            "reason": (
                "Private repo — access confirmed."
                if private
                else "Public repo — ready to test."
            ),
        }
    except urllib.error.HTTPError as exc:
        # Distinguish "rate limited" from "private". Anonymous GitHub API is only
        # 60 req/hour per IP; when exhausted, GitHub returns 403 with the
        # rate-limit remaining header at 0 — which must NOT be shown as "private".
        remaining = None
        try:
            remaining = exc.headers.get("X-RateLimit-Remaining")
        except Exception:  # noqa: BLE001
            pass
        rate_limited = exc.code == 403 and remaining == "0"
        used_token = bool(_auth_token(token))
        if rate_limited:
            return {
                "valid_url": True,
                "accessible": False,
                "private": None,
                "needs_auth": not used_token,
                "rate_limited": True,
                "owner": owner,
                "repo": repo,
                "reason": (
                    "GitHub API rate limit reached. Connect GitHub (in Settings) "
                    "to raise the limit and continue."
                    if not used_token
                    else "GitHub API rate limit reached — try again shortly."
                ),
            }
        if exc.code == 404:
            # 404 = private (to a viewer without access) OR doesn't exist.
            return {
                "valid_url": True,
                "accessible": False,
                "private": True,
                "needs_auth": True,
                "owner": owner,
                "repo": repo,
                "reason": (
                    "Private or not found — connect GitHub to grant access."
                    if not used_token
                    else "Not found, or your connected account can't access it."
                ),
            }
        if exc.code in (401, 403):
            return {
                "valid_url": True,
                "accessible": False,
                "private": None,
                "needs_auth": True,
                "owner": owner,
                "repo": repo,
                "reason": f"GitHub denied access ({exc.code}) — connect GitHub in Settings.",
            }
        return {
            "valid_url": True,
            "accessible": False,
            "private": None,
            "needs_auth": False,
            "owner": owner,
            "repo": repo,
            "reason": f"GitHub error ({exc.code}).",
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "valid_url": True,
            "accessible": False,
            "private": None,
            "needs_auth": False,
            "owner": owner,
            "repo": repo,
            "reason": f"Could not reach GitHub: {exc}",
        }


_SOURCE_EXTS = (
    ".py",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".vue",
    ".svelte",
    ".java",
    ".go",
    ".rb",
    ".php",
    ".cs",
    ".rs",
    ".kt",
    ".swift",
    ".c",
    ".cc",
    ".cpp",
    ".h",
    ".hpp",
    ".m",
    ".scala",
    ".sql",
    ".sh",
)
_SKIP_DIRS = (
    "node_modules/",
    "dist/",
    "build/",
    ".venv/",
    "venv/",
    "vendor/",
    "__pycache__/",
    ".git/",
    "site-packages/",
    ".next/",
    "target/",
    "coverage/",
    ".min.",
)


def repo_default_branch(owner: str, repo: str, token: Optional[str] = None) -> str:
    try:
        data = json.loads(_get(f"/repos/{owner}/{repo}", token=token).decode("utf-8"))
        return data.get("default_branch") or "main"
    except Exception:  # noqa: BLE001
        return "main"


def list_source_files(
    url: str, token: Optional[str] = None, max_files: int = 40, max_bytes: int = 40000
) -> Dict[str, Any]:
    """Return source files in the repo (bounded), for code review.

    Skips vendored/build dirs and non-source or oversized files; sorts by shallow
    path then size so the most 'central' files come first.
    """
    parsed = parse_repo(url)
    if not parsed:
        raise ValueError(f"Not a valid GitHub repo URL: {url}")
    owner, repo = parsed
    branch = repo_default_branch(owner, repo, token)
    tree = json.loads(
        _get(
            f"/repos/{owner}/{repo}/git/trees/{branch}?recursive=1", token=token
        ).decode("utf-8")
    )
    files: List[Dict[str, Any]] = []
    for it in tree.get("tree", []) or []:
        if not isinstance(it, dict) or it.get("type") != "blob":
            continue
        path = it.get("path", "")
        size = it.get("size", 0) or 0
        low = path.lower()
        if any(seg in low for seg in _SKIP_DIRS):
            continue
        if not low.endswith(_SOURCE_EXTS):
            continue
        if size > max_bytes:
            continue
        files.append({"path": path, "size": size})
    files.sort(key=lambda f: (f["path"].count("/"), f["size"]))
    return {
        "owner": owner,
        "repo": repo,
        "branch": branch,
        "files": files[:max_files],
        "total": len(files),
        "truncated_tree": bool(tree.get("truncated")),
    }


_TEST_DIR_HINTS = ("tests/", "test/", "__tests__/", "spec/", "specs/")


def _looks_like_test(path: str) -> Optional[str]:
    """Return the language ('py'|'js') if a path looks like a unit-test file."""
    low = path.lower()
    base = low.rsplit("/", 1)[-1]
    in_test_dir = any(h in low for h in _TEST_DIR_HINTS)
    # Python
    if base.endswith(".py") and (
        base.startswith("test_")
        or base.endswith("_test.py")
        or (in_test_dir and base != "__init__.py")
    ):
        return "py"
    # JS / TS
    if base.endswith(
        (
            ".test.js",
            ".test.jsx",
            ".test.ts",
            ".test.tsx",
            ".spec.js",
            ".spec.jsx",
            ".spec.ts",
            ".spec.tsx",
        )
    ):
        return "js"
    if in_test_dir and base.endswith((".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")):
        return "js"
    return None


def list_test_files(
    url: str, token: Optional[str] = None, max_files: int = 200
) -> Dict[str, Any]:
    """Detect EXISTING unit-test files in a repo (bounded).

    Returns {owner, repo, branch, files:[{path,lang}], langs:set-as-list,
    has_tests:bool}. Used by the repo workflow to decide whether to run the
    project's own tests (preferred) or generate a suite.
    """
    parsed = parse_repo(url)
    if not parsed:
        raise ValueError(f"Not a valid GitHub repo URL: {url}")
    owner, repo = parsed
    branch = repo_default_branch(owner, repo, token)
    try:
        tree = json.loads(
            _get(
                f"/repos/{owner}/{repo}/git/trees/{branch}?recursive=1", token=token
            ).decode("utf-8")
        )
    except Exception:  # noqa: BLE001
        return {
            "owner": owner,
            "repo": repo,
            "branch": branch,
            "files": [],
            "langs": [],
            "has_tests": False,
        }
    files: List[Dict[str, str]] = []
    langs: set = set()
    for it in tree.get("tree", []) or []:
        if not isinstance(it, dict) or it.get("type") != "blob":
            continue
        path = it.get("path", "")
        low = path.lower()
        if any(seg in low for seg in _SKIP_DIRS):
            continue
        lang = _looks_like_test(path)
        if lang:
            files.append({"path": path, "lang": lang})
            langs.add(lang)
        if len(files) >= max_files:
            break
    return {
        "owner": owner,
        "repo": repo,
        "branch": branch,
        "files": files,
        "langs": sorted(langs),
        "has_tests": bool(files),
    }


def get_file_text(
    owner: str, repo: str, path: str, token: Optional[str] = None, max_chars: int = 8000
) -> str:
    """Fetch a single file's text (truncated for the LLM)."""
    try:
        raw = _get(
            f"/repos/{owner}/{repo}/contents/{path}",
            accept="application/vnd.github.raw",
            token=token,
        ).decode("utf-8", errors="replace")
    except Exception as exc:  # noqa: BLE001
        return f"(could not fetch {path}: {exc})"
    return raw[:max_chars] + ("\n… (truncated)" if len(raw) > max_chars else "")


def fetch_repo_plan(url: str, token: Optional[str] = None) -> str:
    """Return a plan-like text describing the repo's purpose and modules."""

    parsed = parse_repo(url)
    if not parsed:
        raise ValueError(f"Not a valid GitHub repo URL: {url}")
    owner, repo = parsed

    lines: List[str] = [
        f"Functional overview derived from GitHub repo {owner}/{repo}",
        "",
    ]

    # README as the functional description
    try:
        readme = _get(
            f"/repos/{owner}/{repo}/readme",
            accept="application/vnd.github.raw",
            token=token,
        ).decode("utf-8", errors="replace")
        lines.append(readme.strip())
    except Exception as exc:  # noqa: BLE001
        lines.append(f"(README unavailable: {exc})")

    # Top-level entries as a proxy for modules/features
    try:
        contents = json.loads(
            _get(f"/repos/{owner}/{repo}/contents", token=token).decode("utf-8")
        )
        modules = [c["name"] for c in contents if isinstance(c, dict) and c.get("name")]
        if modules:
            lines += ["", "Modules / areas to consider testing:"]
            lines += [f"- {name}" for name in modules]
    except Exception:  # noqa: BLE001
        pass

    return "\n".join(lines)
