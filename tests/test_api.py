import base64

import pytest
from fastapi.testclient import TestClient

from fincore.config import Settings
from fincore.sample_data import generate
from fincore.server.app import create_app


@pytest.fixture
def hosted(tmp_path):
    s = Settings(_env_file=None, deploy_mode="hosted", data_dir=tmp_path, rate_limit_per_minute=3,
                 rate_limit_per_day=100, profile_path=tmp_path / "none.toml")
    with TestClient(create_app(s), base_url="https://testserver") as c:
        yield c


@pytest.fixture
def local(tmp_path):
    s = Settings(_env_file=None, deploy_mode="local", data_dir=tmp_path, profile_path=tmp_path / "none.toml",
                 sandbox_mode="local-subprocess")
    with TestClient(create_app(s)) as c:
        yield c


def test_meta_has_single_app_name(local):
    m = local.get("/api/meta").json()
    assert m["app_name"] == Settings(_env_file=None).app_name and m["mode"] == "local"
    assert m["disclaimer"]


def test_sample_then_dashboard_tools(local):
    assert local.post("/api/sample").status_code == 200
    cf = local.post("/api/tools/get_cash_flow", json={"period": "all"}).json()
    assert cf["income"]["display"].startswith("₹")
    assert local.post("/api/tools/nope").status_code == 404
    assert local.post("/api/tools/compare_periods", json={"month_a": "1999-01", "month_b": "2026-10"}).status_code == 400


def test_chat_and_report(local):
    local.post("/api/sample")
    r = local.post("/api/chat", json={"message": "Which subscriptions overlap?"}).json()
    assert r["status"] == "ok" and r["trace"] and r["steps"]
    rep = local.post("/api/report").json()
    assert rep["status"] == "ok" and rep["opportunities"]


def test_upload_txt_and_delete(local):
    name, text = generate()[1]
    r = local.post("/api/upload", files=[("files", (name, text.encode(), "text/plain"))]).json()
    assert r["results"][0]["status"] == "added"
    bad = local.post("/api/upload", files=[("files", ("x.txt", b"hello", "text/plain"))]).json()
    assert bad["results"][0]["status"] == "error" and bad["results"][0]["error"] == "Unsupported statement format."
    assert local.delete("/api/data").json()["deleted"]
    assert local.get("/api/statements").json()["statements"] == []


def test_hosted_sessions_are_isolated(hosted, tmp_path):
    hosted.post("/api/sample")
    assert hosted.get("/api/meta").json()["session"]["data"] == "sample"
    s = Settings(_env_file=None, deploy_mode="hosted", data_dir=tmp_path)
    other = TestClient(hosted.app, base_url="https://testserver")
    assert other.get("/api/meta").json()["session"]["statements"] == 0


def test_hosted_gmail_disabled(hosted):
    assert hosted.post("/api/gmail/sync", json={}).status_code == 403


def test_rate_limit(hosted):
    hosted.post("/api/sample")
    codes = [hosted.post("/api/chat", json={"message": "income?"}).status_code for _ in range(4)]
    assert codes[:3] == [200, 200, 200] and codes[3] == 429


def test_basic_auth(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, basic_auth_user="judge", basic_auth_password="pw")
    with TestClient(create_app(s)) as c:
        assert c.get("/api/meta").status_code == 401
        assert c.get("/api/health").status_code == 200
        tok = base64.b64encode(b"judge:pw").decode()
        assert c.get("/api/meta", headers={"Authorization": f"Basic {tok}"}).status_code == 200


def test_overview_endpoint(local):
    assert local.post("/api/overview").status_code == 409
    local.post("/api/sample")
    r = local.post("/api/overview").json()
    assert r["status"] == "ok" and len(r["suggestions"]) == 3
    home = local.get("/api/dashboard/home").json()
    assert not home["empty"] and home["card_dues"] and home["fees"]["items"]


def test_upload_without_sandbox_config_reports_clearly(tmp_path):
    s = Settings(_env_file=None, data_dir=tmp_path, profile_path=tmp_path / "none.toml",
                 sandbox_mode="remote", sandcovery_api_key="")  # remote chosen but no key
    with TestClient(create_app(s)) as c:
        name, text = generate()[1]
        r = c.post("/api/upload", files=[("files", (name, text.encode(), "text/plain"))]).json()
        assert r["results"][0]["status"] == "error" and "not configured" in r["results"][0]["error"]


def test_default_sandbox_is_local_subprocess_after_d22_tripwire():
    assert Settings(_env_file=None).sandbox_mode == "local-subprocess"


def test_one_file_at_a_time_upload_then_categorize_once(local):
    """The web app's progress bar sends files one by one with categorize=false, then calls /api/categorize."""
    (n1, t1), (n2, t2) = generate()[0], generate()[1]
    r1 = local.post("/api/upload?categorize=false", files=[("files", (n1, t1.encode(), "text/plain"))]).json()
    r2 = local.post("/api/upload?categorize=false", files=[("files", (n2, t2.encode(), "text/plain"))]).json()
    assert r1["results"][0]["status"] == r2["results"][0]["status"] == "added"
    assert r1["categorize"] is None and r2["categorize"] is None      # not run per file
    assert local.post("/api/categorize").json()["categorize"] is not None
    assert len(local.get("/api/statements").json()["statements"]) == 2  # the second file did not wipe the first


def test_categorize_with_no_data_is_a_no_op(local):
    local.delete("/api/data")
    assert local.post("/api/categorize").json() == {"categorize": None}
