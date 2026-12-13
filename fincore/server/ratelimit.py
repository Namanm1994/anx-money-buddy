"""LLM-run rate limits (D18). In memory; every value comes from env so it can be raised during
judging without a code change.

Buckets, all checked before anything is counted (a refused request uses no budget):
  * per session cookie, per minute   (RATE_LIMIT_PER_MINUTE, default 30)
  * per client IP, per minute        (RATE_LIMIT_PER_IP_MINUTE, default 60: higher, because offices and
                                      mobile carriers put many people behind one IP)
  * per client IP, per day           (RATE_LIMIT_PER_IP_DAY, default 300: one script cannot burn the
                                      whole site's daily budget)
  * site-wide, per day               (RATE_LIMIT_PER_DAY, default 2000)

The IP bucket is what stops a client that drops its cookie on every request. Only LLM endpoints are
limited; dashboards and uploads keep working when a limit is hit.
"""
from __future__ import annotations

import ipaddress
import threading
import time
from collections import defaultdict, deque
from datetime import date


class RateLimited(Exception):
    def __init__(self, message: str, retry_after: int):
        super().__init__(message)
        self.retry_after = retry_after


MINUTE_MSG = "You're asking a lot of questions very fast. Please wait a minute and try again. Dashboards keep working."
IP_DAY_MSG = "Daily question limit reached for your network. Dashboards keep working; try again tomorrow."
SITE_DAY_MSG = "Demo limit reached for today, try tomorrow. Dashboards keep working."


class RateLimiter:
    def __init__(self, per_minute: int, per_day: int, per_ip_minute: int = 60, per_ip_day: int = 300,
                 clock=time.monotonic, today=date.today):
        self.per_minute = per_minute
        self.per_day = per_day
        self.per_ip_minute = per_ip_minute
        self.per_ip_day = per_ip_day
        self._clock = clock
        self._today = today
        self._sid_hits: dict[str, deque[float]] = defaultdict(deque)
        self._ip_hits: dict[str, deque[float]] = defaultdict(deque)
        self._ip_day: dict[str, int] = defaultdict(int)
        self._day = today()
        self._day_count = 0
        self._lock = threading.Lock()

    @staticmethod
    def _trim(q: deque[float], now: float) -> None:
        while q and now - q[0] >= 60:
            q.popleft()

    def check(self, session: str | None, ip: str | None = None) -> None:
        with self._lock:
            now = self._clock()
            if self._today() != self._day:
                self._day, self._day_count = self._today(), 0
                self._ip_day.clear()
            if self._day_count >= self.per_day:
                raise RateLimited(SITE_DAY_MSG, 3600)
            if ip and self._ip_day[ip] >= self.per_ip_day:
                raise RateLimited(IP_DAY_MSG, 3600)
            buckets = []
            if session:
                buckets.append((self._sid_hits[session], self.per_minute))
            if ip:
                buckets.append((self._ip_hits[ip], self.per_ip_minute))
            for q, limit in buckets:
                self._trim(q, now)
                if len(q) >= limit:
                    raise RateLimited(MINUTE_MSG, int(60 - (now - q[0])) + 1)
            for q, _ in buckets:
                q.append(now)
            if ip:
                self._ip_day[ip] += 1
            self._day_count += 1
            if len(self._ip_hits) > 10_000:  # forget idle visitors so memory stays bounded
                for key in [k for k, q in self._ip_hits.items() if not q or now - q[-1] >= 60]:
                    del self._ip_hits[key]
                for key in [k for k, q in self._sid_hits.items() if not q or now - q[-1] >= 60]:
                    del self._sid_hits[key]

    def usage(self) -> dict:
        return {"today": self._day_count, "per_day": self.per_day, "per_minute": self.per_minute}


def parse_networks(raw: str) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    nets = []
    for part in (raw or "").split(","):
        part = part.strip()
        if part:
            nets.append(ipaddress.ip_network(part, strict=False))
    return nets


def is_trusted(ip: str | None, nets) -> bool:
    return bool(ip) and _in(ip, nets)


def _in(ip: str, nets) -> bool:
    try:
        addr = ipaddress.ip_address(ip.strip())
    except ValueError:
        return False
    return any(addr in n for n in nets)


def client_ip(peer: str | None, forwarded_for: str | None, trusted) -> str:
    """The visitor's IP. X-Forwarded-For is believed only when the direct peer is a trusted proxy;
    then the right-most address that is not itself a trusted proxy is the client (anything to its
    left could be forged by the client)."""
    peer = peer or "unknown"
    if not forwarded_for or not _in(peer, trusted):
        return peer
    hops = [h.strip() for h in forwarded_for.split(",") if h.strip()]
    for hop in reversed(hops):
        if not _in(hop, trusted):
            return hop
    return hops[0] if hops else peer
