"""LLM-run rate limits (D18): per visitor per minute + site-wide per day. In memory;
values come from env so they can be raised during judging without a code change."""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from datetime import date


class RateLimited(Exception):
    def __init__(self, message: str, retry_after: int):
        super().__init__(message)
        self.retry_after = retry_after


class RateLimiter:
    def __init__(self, per_minute: int, per_day: int, clock=time.monotonic, today=date.today):
        self.per_minute = per_minute
        self.per_day = per_day
        self._clock = clock
        self._today = today
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._day = today()
        self._day_count = 0
        self._lock = threading.Lock()

    def check(self, visitor: str) -> None:
        with self._lock:
            now = self._clock()
            if self._today() != self._day:
                self._day, self._day_count = self._today(), 0
            if self._day_count >= self.per_day:
                raise RateLimited("Demo limit reached, try tomorrow. Dashboards keep working.", 3600)
            q = self._hits[visitor]
            while q and now - q[0] >= 60:
                q.popleft()
            if len(q) >= self.per_minute:
                raise RateLimited("Too many requests. Please wait a minute.", int(60 - (now - q[0])) + 1)
            q.append(now)
            self._day_count += 1

    def usage(self) -> dict:
        return {"today": self._day_count, "per_day": self.per_day, "per_minute": self.per_minute}
