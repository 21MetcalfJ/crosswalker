"""FastAPI application — serves API routes and static frontend."""

from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles

from crosswalker.session import SessionStore
from crosswalker.routes import upload, configure, crosswalk, counties, export

app = FastAPI(title="Crosswalker")

# Global session store — lives for the duration of the process
sessions = SessionStore()

# --- Session cookie middleware ---

_COOKIE_NAME = "crosswalker_session"


@app.middleware("http")
async def session_middleware(request: Request, call_next):
    sid = request.cookies.get(_COOKIE_NAME)
    if not sid or sessions.get(sid) is None:
        sid = sessions.create()
    request.state.session_id = sid
    request.state.session = sessions.get(sid)
    response: Response = await call_next(request)
    response.set_cookie(_COOKIE_NAME, sid, httponly=True, samesite="lax")
    return response


# --- API routes ---

app.include_router(upload.router, prefix="/api")
app.include_router(configure.router, prefix="/api")
app.include_router(crosswalk.router, prefix="/api")
app.include_router(counties.router, prefix="/api")
app.include_router(export.router, prefix="/api")

# --- Static files (frontend) ---

_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend_dist"
if _FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")
