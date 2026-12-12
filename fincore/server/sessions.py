"""Per-visitor stores. Local: one persistent store. Hosted: in-memory store per
session id, evicted after inactivity; nothing persists beyond the session (P7)."""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field

from fincore.config import Settings
from fincore.profile import Profile, load_profile
from fincore.store import Store

SESSION_TTL_S = 2 * 3600
MAX_SESSIONS = 500


@dataclass
class Session:
    sid: str
    store: Store
    profile: Profile
    last_used: float = field(default_factory=time.monotonic)
    label: str = "empty"  # empty | sample | uploads | gmail


class SessionManager:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._lock = threading.Lock()
        self._sessions: dict[str, Session] = {}
        self._local: Session | None = None
        if not settings.is_hosted:
            store = Store(settings.data_dir / "local.db")
            self._local = Session("local", store, load_profile(settings.profile_path),
                                  label="uploads" if store.statements() else "empty")

    @staticmethod
    def new_sid() -> str:
        return secrets.token_urlsafe(18)

    def get(self, sid: str | None) -> Session:
        if self._local is not None:
            self._local.last_used = time.monotonic()
            return self._local
        with self._lock:
            self._evict()
            if sid and sid in self._sessions:
                s = self._sessions[sid]
                s.last_used = time.monotonic()
                return s
            if len(self._sessions) >= MAX_SESSIONS:
                oldest = min(self._sessions.values(), key=lambda x: x.last_used)
                self._drop(oldest.sid)
            sid = sid or self.new_sid()
            s = Session(sid, Store(":memory:"), Profile())
            self._sessions[sid] = s
            return s

    def mcp_session(self) -> Session:
        """Store the MCP server reads: the local store, or a shared sample store when hosted."""
        if self._local is not None:
            return self._local
        with self._lock:
            if "__mcp_sample__" not in self._sessions:
                from fincore.sample_data import SAMPLE_PROFILE, load_sample
                store = Store(":memory:")
                load_sample(store)
                self._sessions["__mcp_sample__"] = Session("__mcp_sample__", store, SAMPLE_PROFILE, label="sample")
            s = self._sessions["__mcp_sample__"]
            s.last_used = time.monotonic()
            return s

    def _evict(self) -> None:
        now = time.monotonic()
        for sid in [k for k, v in self._sessions.items() if now - v.last_used > SESSION_TTL_S and k != "__mcp_sample__"]:
            self._drop(sid)

    def _drop(self, sid: str) -> None:
        s = self._sessions.pop(sid, None)
        if s:
            s.store.close()

    def count(self) -> int:
        return len(self._sessions)
