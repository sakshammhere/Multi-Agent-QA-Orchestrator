"""Probe whether the configured OpenAI gateway supports /audio/speech (TTS).

Reads credentials from .env internally and never prints secrets. Prints only the
HTTP status and a short summary so we know if we can use OpenAI TTS for the demo
voiceover, or need a fallback.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
import urllib.error


def load_env(path: str = ".env") -> dict:
    env = {}
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            m = re.match(r"\s*([A-Za-z0-9_]+)\s*=\s*(.*)\s*$", line)
            if not m:
                continue
            k, v = m.group(1), m.group(2).strip()
            if v and v[0] in "\"'" and v[-1] == v[0]:
                v = v[1:-1]
            env[k] = v
    return env


def main() -> int:
    env = load_env()
    base = (env.get("openai_base_url") or env.get("OPENAI_BASE_URL") or "").rstrip("/")
    key = env.get("openai_api_key") or env.get("OPENAI_API_KEY") or ""
    if not base or not key:
        print("MISSING base or key")
        return 2

    voice = sys.argv[1] if len(sys.argv) > 1 else "onyx"
    model = sys.argv[2] if len(sys.argv) > 2 else "tts-1"
    body = json.dumps(
        {
            "model": model,
            "voice": voice,
            "input": "This is a voiceover test for the QA agent demo.",
        }
    ).encode()
    req = urllib.request.Request(
        f"{base}/audio/speech",
        data=body,
        method="POST",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = resp.read()
        ok = (
            data[:3] == b"ID3"
            or data[:2] == b"\xff\xfb"
            or data[:4] == b"OggS"
            or len(data) > 2000
        )
        with open("/tmp/tts_probe_out", "wb") as fh:
            fh.write(data)
        print(
            f"HTTP {resp.status} bytes={len(data)} looks_like_audio={ok} voice={voice} model={model}"
        )
        return 0
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        print(f"HTTP {exc.code} error: {detail}")
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR {type(exc).__name__}: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
