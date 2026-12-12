"""D23: provider pool — 80% switch, cooling, 429 rotation, per-turn pinning, no keys in logs."""
import json
import logging

import httpx
import pytest

from fincore.llm.client import LLMError, make_client
from fincore.llm.pool import PooledClient, ProviderPool, Route, get_pool, parse_duration, parse_routes

MSG = [{"role": "user", "content": "hi"}]
OK = {"choices": [{"message": {"content": "hello"}}]}


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


def routes(*specs):
    return [Route(name=n, base_url=f"https://{n}.test/v1", model=f"m-{n}", api_key_env=f"KEY_{n.upper()}",
                  quota=q, daily_limit=lim) for n, q, lim in specs]


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    for n in ("a", "b", "c", "or", "groq"):
        monkeypatch.setenv(f"KEY_{n.upper()}", f"sk-secret-{n}-123456")


def make_pool(handler, *specs, clock=None):
    return ProviderPool(routes(*specs), transport=httpx.MockTransport(handler), clock=clock or Clock())


def host(req):
    return req.url.host.split(".")[0]


def test_parse_duration():
    assert parse_duration("2m59.56s") == pytest.approx(179.56)
    assert parse_duration("120ms") == pytest.approx(0.12)
    assert parse_duration("1h2m") == 3720
    assert parse_duration("30") == 30
    assert parse_duration("") is None


def test_routes_config_rejects_inline_keys():
    with pytest.raises(LLMError, match="api_key_env"):
        parse_routes(json.dumps([{"name": "x", "base_url": "u", "model": "m", "api_key": "sk-1"}]))
    with pytest.raises(LLMError):
        parse_routes("not json")
    r = parse_routes(json.dumps([{"name": "x", "base_url": "u", "model": "m", "api_key_env": "K"}]))
    assert r[0].quota == "counter"


def test_counter_switches_at_80_percent_between_turns_only():
    seen = []

    def handler(req):
        seen.append(host(req))
        return httpx.Response(200, json=OK)

    pool = make_pool(handler, ("a", "counter", 5), ("b", "counter", 100))
    turn = PooledClient(pool)
    for _ in range(6):  # one long turn stays pinned even past the threshold
        turn.chat(MSG)
    assert set(seen) == {"a"}
    nxt = PooledClient(pool)
    nxt.chat(MSG)
    assert seen[-1] == "b"
    assert pool.routes[0].cooling_until > 0  # cooled until its window resets


def test_cooling_ends_at_reset_time():
    clock = Clock()
    seen = []

    def handler(req):
        seen.append(host(req))
        return httpx.Response(200, json=OK)

    pool = make_pool(handler, ("a", "counter", 1), ("b", "counter", 100), clock=clock)
    PooledClient(pool).chat(MSG)
    PooledClient(pool).chat(MSG)
    assert seen == ["a", "b"]
    clock.t += 24 * 3600 + 1
    PooledClient(pool).chat(MSG)
    assert seen[-1] == "a"


def test_429_marks_cooling_and_retries_next_route():
    seen = []

    def handler(req):
        seen.append(host(req))
        if host(req) == "a":
            return httpx.Response(429, headers={"retry-after": "60"})
        return httpx.Response(200, json=OK)

    clock = Clock()
    pool = make_pool(handler, ("a", "counter", 100), ("b", "counter", 100), clock=clock)
    turn = PooledClient(pool)
    assert turn.chat(MSG).content == "hello"
    assert seen == ["a", "b"]
    assert pool.routes[0].cooling_until == clock.t + 60
    assert turn.route.name == "b"


def test_429_without_reset_cools_24h_and_all_exhausted_errors():
    def handler(req):
        return httpx.Response(429)

    clock = Clock()
    pool = make_pool(handler, ("a", "counter", 100), ("b", "counter", 100), clock=clock)
    with pytest.raises(LLMError, match="limit"):
        PooledClient(pool).chat(MSG)
    assert all(r.cooling_until == clock.t + 24 * 3600 for r in pool.routes)


def test_other_errors_do_not_rotate():
    def handler(req):
        return httpx.Response(500)

    pool = make_pool(handler, ("a", "counter", 100), ("b", "counter", 100))
    with pytest.raises(LLMError, match="HTTP 500"):
        PooledClient(pool).chat(MSG)
    assert pool.routes[0].cooling_until == 0


def test_openrouter_quota_from_key_endpoint():
    def handler(req):
        if req.url.path.endswith("/key"):
            return httpx.Response(200, json={"data": {"free_model_daily_requests":
                                                      {"limit": 1000, "remaining": 150, "used": 850}}})
        return httpx.Response(200, json=OK)

    pool = make_pool(handler, ("or", "openrouter", None), ("b", "counter", 100))
    turn = PooledClient(pool)
    turn.chat(MSG)
    assert turn.route.name == "b"  # 850/1000 >= 80% -> skipped
    assert pool.routes[0].limit == 1000 and pool.routes[0].cooling_until > 0


def test_openrouter_under_threshold_is_used():
    def handler(req):
        if req.url.path.endswith("/key"):
            return httpx.Response(200, json={"data": {"free_model_daily_requests":
                                                      {"limit": 1000, "remaining": 900, "used": 100}}})
        return httpx.Response(200, json=OK)

    pool = make_pool(handler, ("or", "openrouter", None), ("b", "counter", 100))
    turn = PooledClient(pool)
    turn.chat(MSG)
    assert turn.route.name == "or"


def test_groq_headers_drive_quota():
    def handler(req):
        return httpx.Response(200, json=OK, headers={"x-ratelimit-limit-requests": "100",
                                                     "x-ratelimit-remaining-requests": "15",
                                                     "x-ratelimit-reset-requests": "2m"})

    clock = Clock()
    pool = make_pool(handler, ("groq", "groq", None), ("b", "counter", 100), clock=clock)
    PooledClient(pool).chat(MSG)
    assert pool.routes[0].used == 85 and pool.routes[0].reset_at == clock.t + 120
    turn = PooledClient(pool)
    turn.chat(MSG)
    assert turn.route.name == "b"
    assert pool.routes[0].cooling_until == clock.t + 120


def test_route_without_key_is_skipped(monkeypatch):
    monkeypatch.delenv("KEY_A")
    pool = make_pool(lambda req: httpx.Response(200, json=OK), ("a", "counter", 100), ("b", "counter", 100))
    turn = PooledClient(pool)
    turn.chat(MSG)
    assert turn.route.name == "b"


def test_no_keys_in_logs_or_errors(caplog):
    caplog.set_level(logging.DEBUG)

    def handler(req):
        if req.url.path.endswith("/key"):
            return httpx.Response(401)
        return httpx.Response(429)

    pool = make_pool(handler, ("or", "openrouter", None), ("a", "counter", 100))
    with pytest.raises(LLMError) as err:
        PooledClient(pool).chat(MSG)
    blob = caplog.text + str(err.value) + repr(pool.routes) + json.dumps(pool.status())
    assert "sk-secret" not in blob


def test_make_client_pool(settings, monkeypatch):
    cfg = json.dumps([{"name": "a", "base_url": "https://a.test/v1", "model": "m", "api_key_env": "KEY_A"}])
    s = settings.model_copy(update={"llm_provider": "pool", "llm_routes": cfg})
    c = make_client(s)
    assert isinstance(c, PooledClient) and c.pool is get_pool(s)
