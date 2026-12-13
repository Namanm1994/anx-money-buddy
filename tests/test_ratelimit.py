"""D18 abuse protection: session + IP buckets, trusted-proxy IP, dashboards unaffected."""
import pytest
from fastapi.testclient import TestClient

from fincore.config import Settings
from fincore.server.app import create_app
from fincore.server.ratelimit import RateLimited, RateLimiter, client_ip, parse_networks


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def test_cookie_dropping_client_is_caught_by_ip_bucket():
    lim = RateLimiter(per_minute=3, per_day=1000, per_ip_minute=5, clock=Clock())
    for i in range(5):
        lim.check(f"fresh-session-{i}", "1.2.3.4")  # new cookie every time
    with pytest.raises(RateLimited):
        lim.check("fresh-session-99", "1.2.3.4")
    lim.check("someone-else", "5.6.7.8")  # other visitors unaffected


def test_session_bucket_and_minute_window_resets():
    clock = Clock()
    lim = RateLimiter(per_minute=2, per_day=1000, per_ip_minute=100, clock=clock)
    lim.check("s", "1.1.1.1")
    lim.check("s", "1.1.1.1")
    with pytest.raises(RateLimited) as exc:
        lim.check("s", "1.1.1.1")
    assert 1 <= exc.value.retry_after <= 61
    clock.t = 61
    lim.check("s", "1.1.1.1")


def test_refused_requests_use_no_budget():
    lim = RateLimiter(per_minute=1, per_day=1000, clock=Clock())
    lim.check("s", "1.1.1.1")
    for _ in range(5):
        with pytest.raises(RateLimited):
            lim.check("s", "1.1.1.1")
    assert lim.usage()["today"] == 1


def test_ip_daily_cap_protects_site_budget():
    clock = Clock()
    lim = RateLimiter(per_minute=1000, per_day=1000, per_ip_minute=1000, per_ip_day=3, clock=clock)
    for _ in range(3):
        lim.check(None, "9.9.9.9")
    with pytest.raises(RateLimited, match="network"):
        lim.check(None, "9.9.9.9")
    lim.check(None, "8.8.8.8")


def test_forwarded_for_only_trusted_from_trusted_proxy():
    trusted = parse_networks("10.0.0.0/8,127.0.0.1")
    assert client_ip("203.0.113.9", "1.2.3.4", trusted) == "203.0.113.9"  # untrusted peer: header ignored
    assert client_ip("10.0.0.5", "1.2.3.4", trusted) == "1.2.3.4"
    assert client_ip("10.0.0.5", "6.6.6.6, 1.2.3.4", trusted) == "1.2.3.4"  # left part could be forged
    assert client_ip("10.0.0.5", "1.2.3.4, 10.0.0.7", trusted) == "1.2.3.4"  # skip chained proxies
    assert client_ip("127.0.0.1", None, trusted) == "127.0.0.1"


def test_api_ip_limit_returns_friendly_429_and_dashboards_keep_working(tmp_path):
    s = Settings(_env_file=None, deploy_mode="hosted", data_dir=tmp_path, rate_limit_per_minute=100,
                 rate_limit_per_ip_minute=2)  # TestClient peer is "testclient"
    app = create_app(s)
    codes = []
    for _ in range(3):
        with TestClient(app, base_url="https://testserver") as c:  # fresh cookie jar every time
            c.post("/api/sample")
            r = c.post("/api/chat", json={"message": "income?"})
            codes.append(r.status_code)
    assert codes == [200, 200, 429]
    assert "wait a minute" in r.json()["detail"] and "Retry-After" in r.headers
    assert c.get("/api/dashboard/home").status_code == 200


def test_proxy_without_forwarded_for_falls_back_to_session_only(tmp_path):
    # peer 127.0.0.1 is a trusted proxy; with no X-Forwarded-For every visitor would share one IP bucket
    s = Settings(_env_file=None, deploy_mode="hosted", data_dir=tmp_path, rate_limit_per_minute=100,
                 rate_limit_per_ip_minute=1, trusted_proxies="127.0.0.1")
    app = create_app(s)
    codes = []
    for _ in range(3):
        with TestClient(app, base_url="https://testserver", client=("127.0.0.1", 5000)) as c:
            c.post("/api/sample")
            codes.append(c.post("/api/chat", json={"message": "income?"}).status_code)
    assert codes == [200, 200, 200]
    with TestClient(app, base_url="https://testserver", client=("127.0.0.1", 5000)) as c:
        c.post("/api/sample")
        h = {"x-forwarded-for": "198.51.100.7"}
        assert c.post("/api/chat", json={"message": "income?"}, headers=h).status_code == 200
        assert c.post("/api/chat", json={"message": "income?"}, headers=h).status_code == 429
