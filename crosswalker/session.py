"""In-memory session store — dict keyed by UUID."""

from __future__ import annotations

import uuid


class SessionStore:
    """Thread-safe-ish in-memory session store.

    Each session is a plain dict. The caller stores whatever it wants
    (GeoDataFrames, DataFrames, config dicts, crosswalk results).
    """

    def __init__(self) -> None:
        self._sessions: dict[str, dict] = {}

    def create(self) -> str:
        sid = str(uuid.uuid4())
        self._sessions[sid] = {}
        return sid

    def get(self, sid: str) -> dict | None:
        return self._sessions.get(sid)

    def delete(self, sid: str) -> None:
        self._sessions.pop(sid, None)
