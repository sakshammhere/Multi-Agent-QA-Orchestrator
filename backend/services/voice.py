"""Server-side speech-to-text for the voice-over feature.

The browser's Web Speech API is used first (instant, on-device, no cost). This
module is the fallback for browsers that lack it (e.g. Firefox) or when a spoken
clip is recorded and uploaded: it transcribes the audio with the *user's own*
OpenAI key (never a server secret), consistent with the rest of the app.

Configuration:
    OPENAI_TRANSCRIBE_MODEL   transcription model (default: whisper-1). Use a
                              model your key/gateway supports (e.g. whisper-1,
                              gpt-4o-transcribe, gpt-4o-mini-transcribe).
"""

from __future__ import annotations

import os
from typing import Optional

from core.llm import LLMError, _diagnose

TRANSCRIBE_MODEL = os.environ.get("OPENAI_TRANSCRIBE_MODEL", "whisper-1")

# Guard against abuse / accidental huge uploads (~25 MB is OpenAI's limit).
MAX_AUDIO_BYTES = 25 * 1024 * 1024


def transcribe(
    audio: bytes,
    filename: str = "speech.webm",
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    language: Optional[str] = None,
) -> str:
    """Transcribe spoken audio to text. Raises LLMError on any failure."""

    key = (api_key or "").strip()
    if not key:
        raise LLMError(
            "Voice input needs an OpenAI API key. Add yours in "
            "Settings → OpenAI API key, then try again."
        )
    if not audio:
        raise LLMError("No audio was received. Please record and try again.")
    if len(audio) > MAX_AUDIO_BYTES:
        raise LLMError(
            "That recording is too long. Keep it under ~25 MB / a couple of minutes."
        )

    try:
        from openai import OpenAI  # lazy import; optional dependency
    except Exception as exc:  # noqa: BLE001
        raise LLMError("The OpenAI client isn't installed on the server.") from exc

    kwargs = {"api_key": key, "max_retries": 1, "timeout": 60.0}
    if (base_url or "").strip():
        kwargs["base_url"] = base_url.strip()
    client = OpenAI(**kwargs)

    params = {"model": TRANSCRIBE_MODEL, "file": (filename, audio)}
    if language:
        params["language"] = language

    try:
        resp = client.audio.transcriptions.create(**params)
    except Exception as exc:  # noqa: BLE001
        _, message = _diagnose(exc)
        raise LLMError(message) from exc

    text = getattr(resp, "text", None)
    if text is None and isinstance(resp, dict):
        text = resp.get("text")
    text = (text or "").strip()
    if not text:
        raise LLMError("I couldn't make out any speech in that clip. Please try again.")
    return text
