"""LLM access: an OpenAI-compatible client (provider + model from config) and a
guarded wrapper that every call goes through.

GuardedLLM = outbound guard (D16) + "What the LLM saw" trace (D17) + call counting.
Nothing reaches a provider without passing the guard.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from fincore.config import Settings
from fincore.guard import GuardBlocked, OutboundGuard


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)


class LLMError(RuntimeError):
    def __init__(self, message: str, status: int | None = None, headers: dict[str, str] | None = None):
        super().__init__(message)
        self.status = status
        self.headers = headers or {}


class LLMClient(Protocol):
    model: str

    def chat(self, messages: list[dict], tools: list[dict] | None = None, timeout: float | None = None) -> LLMResponse: ...


def is_openrouter(base_url: str) -> bool:
    return (httpx.URL(base_url).host or "").endswith("openrouter.ai")


def privacy_body(base_url: str, zdr: bool) -> dict[str, Any]:
    """Extra request fields that keep prompts private. OpenRouter: only zero-data-retention endpoints
    that don't collect data. Other providers have no such field, so nothing is added."""
    if zdr and is_openrouter(base_url):
        return {"provider": {"zdr": True, "data_collection": "deny"}}
    return {}


class OpenAICompatClient:
    """Works with OpenRouter, Groq, Cerebras, OpenAI, vLLM, Ollama's /v1 ... (P4 parked)."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float = 30.0,
                 transport: httpx.BaseTransport | None = None, zdr: bool = True):
        if not model:
            raise LLMError("LLM_MODEL is not set")
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._timeout = timeout
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._http = httpx.Client(headers=headers, transport=transport)
        self.last_headers: dict[str, str] = {}
        self.extra_body = privacy_body(self.base_url, zdr)

    def chat(self, messages: list[dict], tools: list[dict] | None = None, timeout: float | None = None) -> LLMResponse:
        body: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": 0, **self.extra_body}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        try:
            r = self._http.post(f"{self.base_url}/chat/completions", json=body, timeout=timeout or self._timeout)
        except httpx.HTTPError as exc:
            raise LLMError(f"LLM request failed: {type(exc).__name__}") from exc
        self.last_headers = {k.lower(): v for k, v in r.headers.items()}
        if r.status_code == 404 and self.extra_body.get("provider", {}).get("zdr"):
            raise LLMError(f"OpenRouter has no zero-data-retention endpoint for {self.model} (or the model id is wrong); "
                           "pick a ZDR model. The request was not retried without ZDR.", status=404, headers=self.last_headers)
        if r.status_code >= 400:
            raise LLMError(f"LLM provider returned HTTP {r.status_code}", status=r.status_code,
                           headers=self.last_headers)
        try:
            data = r.json()
            msg = data["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("malformed LLM response") from exc
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            calls.append(ToolCall(id=tc.get("id", ""), name=fn.get("name", ""), arguments=args if isinstance(args, dict) else {}))
        return LLMResponse(content=msg.get("content"), tool_calls=calls)


def _summary(messages: list[dict]) -> str:
    last = messages[-1]
    role = last.get("role")
    text = last.get("content") or ""
    if role == "tool":
        text = f"tool results ({sum(1 for m in messages if m.get('role') == 'tool')} so far)"
    return f"{role}: {text[:90]}"


@dataclass
class TraceEntry:
    status: str  # sent | blocked | error
    summary: str
    request: list[dict] | None = None
    response: dict | None = None
    blocked_type: str | None = None
    blocked_source: str | None = None
    ms: int = 0
    model: str = ""  # provider route + model name; never keys

    def to_dict(self) -> dict:
        return self.__dict__.copy()


class GuardedLLM:
    def __init__(self, client: LLMClient, guard: OutboundGuard):
        self.client = client
        self.guard = guard
        self.trace: list[TraceEntry] = []
        self.calls = 0

    @property
    def model(self) -> str:
        try:
            return getattr(self.client, "model", "unknown")
        except LLMError:
            return "unavailable"

    def chat(self, messages: list[dict], tools: list[dict] | None = None, timeout: float | None = None) -> LLMResponse:
        try:
            self.guard.check_messages(messages)
        except GuardBlocked as blocked:
            self.trace.append(TraceEntry("blocked", f"blocked before sending: {blocked.hit.label}",
                                         blocked_type=blocked.hit.pii_type, blocked_source=blocked.hit.source))
            raise
        outbound = [{k: v for k, v in m.items() if not k.startswith("_")} for m in messages]
        self.calls += 1
        t0 = time.monotonic()
        try:
            resp = self.client.chat(outbound, tools, timeout=timeout)
        except LLMError as exc:
            self.trace.append(TraceEntry("error", str(exc), request=outbound, ms=int((time.monotonic() - t0) * 1000),
                                         model=self.model))
            raise
        out = {"content": resp.content, "tool_calls": [tc.__dict__ for tc in resp.tool_calls]}
        brief = (f"→ {len(resp.tool_calls)} tool call(s): " + ", ".join(tc.name for tc in resp.tool_calls)) \
            if resp.tool_calls else f"→ answer ({len(resp.content or '')} chars)"
        if resp.tool_calls and (resp.content or "").lstrip().upper().startswith("PLAN:"):
            brief += f" · {resp.content.strip().splitlines()[0][:120]}"
        self.trace.append(TraceEntry("sent", f"{_summary(outbound)} {brief}", request=outbound, response=out,
                                     ms=int((time.monotonic() - t0) * 1000), model=self.model))
        return resp


def make_client(settings: Settings) -> LLMClient:
    if settings.llm_provider == "fake":
        from fincore.llm.fake import FakeLLM
        return FakeLLM()
    if settings.llm_provider == "pool":
        from fincore.llm.pool import PooledClient, get_pool
        return PooledClient(get_pool(settings))
    return OpenAICompatClient(settings.llm_base_url, settings.llm_api_key, settings.llm_model, settings.llm_timeout_s,
                              zdr=settings.llm_openrouter_zdr)
