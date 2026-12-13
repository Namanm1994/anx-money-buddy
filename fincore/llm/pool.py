"""LLM provider pool (D23).

A handful of routes (one account per provider) from config. Each turn pins one route; the
pool switches routes only between turns, except that an HTTP 429 marks the route cooling and
the same call is retried on the next route.

A route is skipped when it is cooling, or when its usage has reached `llm_switch_at` (80%) of
its quota; it then cools until the provider's reset time, or 24 hours if the provider gives none.

Quota sources, by route `quota`:
- "openrouter": GET {base_url}/key -> data.free_model_daily_requests {limit, remaining, used};
  resets at UTC midnight. Refreshed at most once a minute.
- "groq": x-ratelimit-limit-requests / -remaining-requests / -reset-requests response headers.
- "counter": a local request counter against `daily_limit`, window 24h from first use.

LLM_ROUTES example (keys are read from the named env vars, never from this value):
[{"name": "openrouter", "base_url": "https://openrouter.ai/api/v1", "model": "...:free",
  "api_key_env": "OPENROUTER_API_KEY", "quota": "openrouter"},
 {"name": "groq", "base_url": "https://api.groq.com/openai/v1", "model": "...",
  "api_key_env": "GROQ_API_KEY", "quota": "groq"}]

Route state (usage, limits, cooling) lives in SQLite locally (data/llm_pool.db) and in
process memory on hosted. Keys are never logged, printed, stored or put in error messages.
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
from pathlib import Path
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable, Literal

import httpx

from fincore.config import Settings
from fincore.llm.client import LLMError, LLMResponse, OpenAICompatClient

log = logging.getLogger(__name__)
DAY = 24 * 3600.0
QUOTA_REFRESH_S = 60.0


@dataclass
class Route:
    name: str
    base_url: str
    model: str
    api_key_env: str
    quota: Literal["openrouter", "groq", "counter"] = "counter"
    daily_limit: int | None = None
    # state
    used: int = 0
    limit: int | None = None
    reset_at: float | None = None
    cooling_until: float = 0.0
    quota_checked_at: float = 0.0
    window_start: float | None = None
    _client: OpenAICompatClient | None = field(default=None, repr=False)

    STATE_FIELDS = ("used", "limit", "reset_at", "cooling_until", "window_start")

    def state(self) -> dict:
        return {k: getattr(self, k) for k in self.STATE_FIELDS}

    def public(self) -> dict:
        return {"name": self.name, "model": self.model, "used": self.used, "limit": self.limit,
                "cooling": self.cooling_until > time.time()}


def parse_duration(text: str) -> float | None:
    """Groq-style reset values: '2m59.56s', '7.66s', '1h2m', '120ms'."""
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    total, found = 0.0, False
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", text):
        found = True
        total += float(num) * {"h": 3600, "m": 60, "s": 1, "ms": 0.001}[unit]
    return total if found else None


def _next_utc_midnight(now: float) -> float:
    d = datetime.fromtimestamp(now, timezone.utc).date() + timedelta(days=1)
    return datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()


def parse_routes(raw: str) -> list[Route]:
    try:
        items = json.loads(raw or "[]")
    except ValueError as exc:
        raise LLMError("LLM_ROUTES is not valid JSON") from exc
    if not isinstance(items, list) or not items:
        raise LLMError("LLM_ROUTES must be a non-empty JSON list")
    routes = []
    for i, it in enumerate(items):
        if not isinstance(it, dict) or "api_key" in it:
            raise LLMError(f"LLM_ROUTES[{i}]: put the key in an env var and name it in api_key_env")
        try:
            routes.append(Route(name=str(it["name"]), base_url=str(it["base_url"]), model=str(it["model"]),
                                api_key_env=str(it["api_key_env"]), quota=it.get("quota", "counter"),
                                daily_limit=it.get("daily_limit")))
        except KeyError as exc:
            raise LLMError(f"LLM_ROUTES[{i}] is missing {exc.args[0]}") from exc
        if routes[-1].quota not in ("openrouter", "groq", "counter"):
            raise LLMError(f"LLM_ROUTES[{i}]: unknown quota type")
    return routes


def _dotenv_value(name: str) -> str:
    """A route key written in .env. pydantic-settings reads .env only for Settings fields and never exports it,
    so OPENROUTER_API_KEY=... in .env was invisible to os.environ and every route looked keyless. Read on demand
    and not copied into os.environ, so child processes (the parse sandbox) never inherit the keys."""
    try:
        from dotenv import dotenv_values
    except ImportError:  # pragma: no cover - python-dotenv ships with pydantic-settings
        return ""
    env_file = Path(os.environ.get("ENV_FILE", ".env"))
    if not env_file.exists():
        return ""
    return str(dotenv_values(env_file).get(name) or "")


class ProviderPool:
    def __init__(self, routes: list[Route], timeout: float = 30.0, switch_at: float = 0.8,
                 transport: httpx.BaseTransport | None = None, clock: Callable[[], float] = time.time,
                 state_path: str | os.PathLike | None = None, zdr: bool = True):
        self.routes = routes
        self.zdr = zdr
        self._db = None
        if state_path is not None:
            self._db = sqlite3.connect(str(state_path), check_same_thread=False)
            self._db.execute("CREATE TABLE IF NOT EXISTS route_state (name TEXT PRIMARY KEY, state TEXT)")
            saved = dict(self._db.execute("SELECT name, state FROM route_state").fetchall())
            for r in routes:
                if r.name in saved:
                    for k, v in json.loads(saved[r.name]).items():
                        if k in Route.STATE_FIELDS:
                            setattr(r, k, v)
        self.timeout = timeout
        self.switch_at = switch_at
        self._transport = transport
        self._clock = clock
        self._lock = threading.Lock()
        self._http = httpx.Client(transport=transport)

    # -- route clients -------------------------------------------------
    def _key(self, route: Route) -> str:
        return os.environ.get(route.api_key_env, "") or _dotenv_value(route.api_key_env)

    def client_for(self, route: Route) -> OpenAICompatClient:
        if route._client is None:
            route._client = OpenAICompatClient(route.base_url, self._key(route), route.model, self.timeout,
                                               transport=self._transport, zdr=self.zdr)
        return route._client

    # -- quota ---------------------------------------------------------
    def _refresh_openrouter(self, route: Route, now: float) -> None:
        if now - route.quota_checked_at < QUOTA_REFRESH_S:
            return
        route.quota_checked_at = now
        try:
            r = self._http.get(f"{route.base_url.rstrip('/')}/key", timeout=10,
                               headers={"Authorization": f"Bearer {self._key(route)}"})
            if r.status_code >= 400:
                log.warning("quota check failed for route %s: HTTP %s", route.name, r.status_code)
                return
            q = (r.json().get("data") or {}).get("free_model_daily_requests") or {}
        except (httpx.HTTPError, ValueError, AttributeError):
            log.warning("quota check failed for route %s", route.name)
            return
        if isinstance(q.get("limit"), int):
            route.limit = q["limit"]
            route.used = int(q.get("used", route.limit - int(q.get("remaining", route.limit))))
            route.reset_at = _next_utc_midnight(now)

    def _record_success(self, route: Route, headers: dict[str, str], now: float) -> None:
        if route.quota == "groq" and "x-ratelimit-limit-requests" in headers:
            try:
                route.limit = int(headers["x-ratelimit-limit-requests"])
                route.used = route.limit - int(headers.get("x-ratelimit-remaining-requests", route.limit))
            except ValueError:
                route.used += 1
            reset = parse_duration(headers.get("x-ratelimit-reset-requests", ""))
            route.reset_at = now + reset if reset is not None else None
            return
        if route.quota == "counter":
            if route.window_start is None or now >= route.window_start + DAY:
                route.window_start, route.used = now, 0
            route.limit = route.daily_limit
            route.reset_at = route.window_start + DAY
        route.used += 1

    def _cool(self, route: Route, now: float, until: float | None = None) -> None:
        route.cooling_until = until if until and until > now else now + DAY
        log.info("LLM route %s cooling for %.0f s", route.name, route.cooling_until - now)

    def _available(self, route: Route, now: float) -> bool:
        if route.cooling_until > now:
            return False
        if route.cooling_until:  # cooled down: provider quota has reset
            route.cooling_until, route.used, route.quota_checked_at = 0.0, 0, 0.0
            route.window_start = None
        if not self._key(route):
            return False
        if route.quota == "openrouter":
            self._refresh_openrouter(route, now)
        if route.limit and route.used >= self.switch_at * route.limit:
            self._cool(route, now, route.reset_at)
            return False
        return True

    def _save(self) -> None:
        if self._db is not None:
            with self._db:
                self._db.executemany("INSERT OR REPLACE INTO route_state(name, state) VALUES (?, ?)",
                                     [(r.name, json.dumps(r.state())) for r in self.routes])

    # -- selection -----------------------------------------------------
    def pick(self, exclude: set[str] = frozenset()) -> Route:
        with self._lock:
            now = self._clock()
            for route in self.routes:
                if route.name not in exclude and self._available(route, now):
                    self._save()
                    return route
            self._save()
        raise LLMError("All AI providers are at their limit right now. Please try again later.")

    def on_success(self, route: Route, headers: dict[str, str]) -> None:
        with self._lock:
            self._record_success(route, headers, self._clock())
            self._save()

    def on_rate_limited(self, route: Route, headers: dict[str, str]) -> None:
        with self._lock:
            now = self._clock()
            wait = parse_duration(headers.get("retry-after", "")) or \
                parse_duration(headers.get("x-ratelimit-reset-requests", ""))
            self._cool(route, now, now + wait if wait else route.reset_at)
            self._save()

    def status(self) -> list[dict]:
        return [r.public() for r in self.routes]


class PooledClient:
    """One per turn: pins a route on first use and keeps it unless the route returns 429."""

    def __init__(self, pool: ProviderPool):
        self.pool = pool
        self.route: Route | None = None

    @property
    def model(self) -> str:
        if self.route is None:
            self.route = self.pool.pick()
        return f"{self.route.name}:{self.route.model}"

    def chat(self, messages: list[dict], tools: list[dict] | None = None, timeout: float | None = None) -> LLMResponse:
        tried: set[str] = set()
        while True:
            if self.route is None:
                self.route = self.pool.pick(exclude=tried)
            route = self.route
            client = self.pool.client_for(route)
            try:
                resp = client.chat(messages, tools, timeout=timeout)
            except LLMError as exc:
                if exc.status == 404 and client.extra_body.get("provider", {}).get("zdr"):
                    # this model has no ZDR endpoint: try the next route (still ZDR), never resend without it
                    tried.add(route.name)
                    self.route = None
                    if len(tried) >= len(self.pool.routes):
                        raise
                    continue
                if exc.status != 429:
                    raise
                self.pool.on_rate_limited(route, exc.headers)
                tried.add(route.name)
                self.route = None
                continue
            self.pool.on_success(route, client.last_headers)
            return resp


_POOL: ProviderPool | None = None
_POOL_KEY: tuple | None = None
_POOL_LOCK = threading.Lock()


def get_pool(settings: Settings) -> ProviderPool:
    """Process-wide pool so quota state survives across requests."""
    global _POOL, _POOL_KEY
    key = (settings.llm_routes, settings.llm_timeout_s, settings.llm_switch_at, settings.llm_openrouter_zdr)
    with _POOL_LOCK:
        if _POOL is None or _POOL_KEY != key:
            state = None
            if not settings.is_hosted:
                settings.data_dir.mkdir(parents=True, exist_ok=True)
                state = settings.data_dir / "llm_pool.db"
            _POOL = ProviderPool(parse_routes(settings.llm_routes), settings.llm_timeout_s, settings.llm_switch_at,
                                 state_path=state, zdr=settings.llm_openrouter_zdr)
            _POOL_KEY = key
        return _POOL
