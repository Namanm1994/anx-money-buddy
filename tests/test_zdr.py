"""OpenRouter zero data retention: on by default, OpenRouter only, fails closed."""
import json

import httpx
import pytest

from fincore.config import Settings
from fincore.llm.client import LLMError, OpenAICompatClient, make_client
from fincore.llm.pool import PooledClient, ProviderPool, Route

OK = {"choices": [{"message": {"content": "hi"}}]}


def _capture(status=200):
    bodies = []

    def handler(request):
        if request.url.path.endswith("/key"):  # OpenRouter quota probe in the pool
            return httpx.Response(200, json={"data": {}})
        bodies.append((request.url.host, json.loads(request.content)))
        return httpx.Response(status, json=OK if status == 200 else {"error": {"message": "No endpoints found"}})
    return bodies, httpx.MockTransport(handler)


def test_openrouter_requests_carry_zdr_and_no_data_collection():
    bodies, t = _capture()
    OpenAICompatClient("https://openrouter.ai/api/v1", "k", "some/model", transport=t).chat([{"role": "user", "content": "x"}])
    assert bodies[0][1]["provider"] == {"zdr": True, "data_collection": "deny"}


def test_other_providers_get_no_provider_field():
    bodies, t = _capture()
    OpenAICompatClient("https://api.groq.com/openai/v1", "k", "llama", transport=t).chat([{"role": "user", "content": "x"}])
    assert "provider" not in bodies[0][1]


def test_zdr_can_be_turned_off():
    bodies, t = _capture()
    OpenAICompatClient("https://openrouter.ai/api/v1", "k", "m", transport=t, zdr=False).chat([{"role": "user", "content": "x"}])
    assert "provider" not in bodies[0][1]


def test_no_zdr_endpoint_fails_closed_and_is_never_resent_without_zdr():
    bodies, t = _capture(status=404)
    c = OpenAICompatClient("https://openrouter.ai/api/v1", "k", "non-zdr/model", transport=t)
    with pytest.raises(LLMError, match="zero-data-retention"):
        c.chat([{"role": "user", "content": "x"}])
    assert len(bodies) == 1 and bodies[0][1]["provider"]["zdr"] is True


def test_settings_default_on_and_reach_the_client():
    s = Settings(llm_provider="openai_compat", llm_model="m", llm_api_key="k")
    assert s.llm_openrouter_zdr is True
    assert make_client(s).extra_body["provider"]["zdr"] is True


def test_pool_skips_a_non_zdr_route_but_stays_zdr(monkeypatch):
    monkeypatch.setenv("KEY_A", "a")
    monkeypatch.setenv("KEY_B", "b")
    sent = []

    def handler(request):
        if request.url.path.endswith("/key"):
            return httpx.Response(200, json={"data": {}})
        body = json.loads(request.content)
        sent.append((body["model"], body.get("provider")))
        if body["model"] == "free/no-zdr":
            return httpx.Response(404, json={"error": {"message": "No endpoints found matching your data policy"}})
        return httpx.Response(200, json=OK)

    routes = [Route("a", "https://openrouter.ai/api/v1", "free/no-zdr", "KEY_A"),
              Route("b", "https://openrouter.ai/api/v1", "zdr/model", "KEY_B")]
    resp = PooledClient(ProviderPool(routes, transport=httpx.MockTransport(handler))).chat([{"role": "user", "content": "x"}])
    assert resp.content == "hi"
    assert [m for m, _ in sent] == ["free/no-zdr", "zdr/model"]
    assert all(p == {"zdr": True, "data_collection": "deny"} for _, p in sent)


def test_pool_with_only_non_zdr_routes_errors(monkeypatch):
    monkeypatch.setenv("KEY_A", "a")
    bodies, t = _capture(status=404)
    pool = ProviderPool([Route("a", "https://openrouter.ai/api/v1", "free/no-zdr", "KEY_A")], transport=t)
    with pytest.raises(LLMError, match="zero-data-retention"):
        PooledClient(pool).chat([{"role": "user", "content": "x"}])
    assert len(bodies) == 1
