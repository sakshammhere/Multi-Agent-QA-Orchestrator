"""FastAPI application entry point.

Run with:  uvicorn backend.main:app --reload
Then open: http://127.0.0.1:8000
"""

from __future__ import annotations

import os

# Load .env BEFORE importing routes/services so Supabase config is available at
# import time (supabase_auth reads env vars when the module is first imported).
try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # noqa: BLE001 - python-dotenv optional; env may be set another way
    pass

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api.routes import router

app = FastAPI(title="Multi-Agent QA Orchestrator", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)

_ROOT = os.path.dirname(os.path.dirname(__file__))
_FRONTEND = os.path.join(_ROOT, "frontend")
_OUTPUTS = os.path.join(_ROOT, "outputs")
os.makedirs(_OUTPUTS, exist_ok=True)


@app.on_event("startup")
def _start_background() -> None:
    try:
        from backend.services import scheduler

        scheduler.start()
    except Exception as exc:  # noqa: BLE001 - scheduler is best-effort
        print(f"[startup] scheduler not started: {exc}")


@app.get("/")
def root() -> FileResponse:
    return FileResponse(os.path.join(_FRONTEND, "landing.html"))


@app.get("/app")
def index() -> FileResponse:
    return FileResponse(os.path.join(_FRONTEND, "index.html"))


@app.get("/shared.html")
def shared_page() -> FileResponse:
    return FileResponse(os.path.join(_FRONTEND, "shared.html"))


@app.get("/landing")
def landing_page() -> FileResponse:
    # Keep /landing as an alias so existing bookmarks still work
    return FileResponse(os.path.join(_FRONTEND, "landing.html"))


if os.path.isdir(_FRONTEND):
    app.mount("/static", StaticFiles(directory=_FRONTEND), name="static")

# Serve run artifacts (screenshots, reports) so the UI can preview them.
app.mount("/outputs", StaticFiles(directory=_OUTPUTS), name="outputs")
