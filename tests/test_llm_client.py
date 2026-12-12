import json

import httpx
import pytest

from fincore.llm.client import LLMError, OpenAICompatClient


def test_parses_tool_calls_and_sends_model():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={"choices": [{"message": {"content": None, "tool_calls": [
            {"id": "a", "type": "function", "function": {"name": "get_cash_flow", "arguments": "{\"period\": \"all\"}"}}]}}]})

    c = OpenAICompatClient("https://llm.example/v1", "k", "some-model", transport=httpx.MockTransport(handler))
    r = c.chat([{"role": "user", "content": "hi"}], tools=[{"type": "function", "function": {"name": "x"}}])
    assert r.tool_calls[0].name == "get_cash_flow" and r.tool_calls[0].arguments == {"period": "all"}
    assert seen["body"]["model"] == "some-model" and seen["auth"] == "Bearer k"


def test_http_error_raises():
    c = OpenAICompatClient("https://llm.example/v1", "", "m", transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    with pytest.raises(LLMError):
        c.chat([{"role": "user", "content": "hi"}])


def test_model_required():
    with pytest.raises(LLMError):
        OpenAICompatClient("https://x", "", "")
