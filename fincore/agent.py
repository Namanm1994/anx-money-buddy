"""Bounded ReAct chat (D11) sharing the core with the report (D14).

Caps: 3 tool rounds (parallel calls in a round count once), 8 tool calls,
6 LLM calls (one kept for the validator retry), 45 s per turn. On a cap hit
there is no half answer: the user gets the raw facts found plus a narrowing hint.
Facts are per turn (D13): follow-ups re-call tools.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from fincore.config import Settings
from fincore.facts import FactSheet
from fincore.guard import GuardBlocked, OutboundGuard
from fincore.llm.client import GuardedLLM, LLMClient, LLMError
from fincore.store import Store
from fincore.tools import TOOLS, openai_tool_schemas, run_tool
from fincore.validator import raw_facts_fallback, validate

CHAT_TOOLS = [n for n, s in TOOLS.items() if s.public]

SYSTEM_PROMPT = """You are a careful personal-finance assistant. You answer questions about the user's own
bank and card statements using ONLY the tools provided.

Rules:
- If you don't know which months exist, call list_data_coverage first.
- Never do arithmetic. Every number you mention must come from a tool result of this turn.
- Never type digits for amounts, percentages, counts or dates. Cite each number ONLY as its placeholder,
  for example "Food rose by {f12}". The app replaces placeholders with exact values.
- If a figure you need is not in a tool result, call a tool that returns it, or say you don't have it.
- Months may be named in words ("October 2026") only if a tool returned that month this turn.
- You may mention funds the user already holds. Never recommend new securities, funds or stocks.
- Keep answers short: a direct answer, then at most five bullet points.
- You are not a licensed financial adviser; frame suggestions as options, not instructions."""


@dataclass
class ChatResult:
    answer: str
    status: str  # ok | fallback | blocked | cap | error | limited
    notice: str = ""
    steps: list[dict] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)
    facts_used: list[dict] = field(default_factory=list)
    blocked: dict | None = None
    counts: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _compact(obj: Any, max_rows: int) -> Any:
    """What the LLM sees from a tool: facts as {id, display}; long lists cut; no raw values."""
    if isinstance(obj, dict):
        if set(obj) == {"id", "value", "display"}:
            return {"id": obj["id"], "display": obj["display"]}
        return {k: _compact(v, max_rows) for k, v in obj.items() if k != "source"}
    if isinstance(obj, list):
        return [_compact(v, max_rows) for v in obj[:max_rows]]
    return obj


class _CapHit(Exception):
    def __init__(self, which: str):
        super().__init__(which)
        self.which = which


def run_chat_turn(store: Store, client: LLMClient, question: str, settings: Settings,
                  own_names: list[str] | None = None) -> ChatResult:
    facts = FactSheet()
    llm = GuardedLLM(client, OutboundGuard(own_names))
    steps: list[dict] = []
    t0 = time.monotonic()
    deadline = t0 + settings.chat_max_seconds
    tool_calls = 0
    rounds = 0
    schemas = openai_tool_schemas(CHAT_TOOLS)
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question, "_origin": "user"},
    ]

    def call(tools: list[dict] | None):
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            raise _CapHit("time")
        if llm.calls >= settings.chat_max_llm_calls:
            raise _CapHit("llm_calls")
        return llm.chat(messages, tools, timeout=min(remaining, settings.llm_timeout_s))

    def result(answer: str, status: str, notice: str = "", used: list[str] | None = None,
               blocked: dict | None = None) -> ChatResult:
        used_facts = [f for f in facts.as_list() if used is None or f["id"] in used]
        return ChatResult(answer=answer, status=status, notice=notice, steps=steps,
                          trace=[e.to_dict() for e in llm.trace], facts_used=used_facts if used else [],
                          blocked=blocked,
                          counts={"rounds": rounds, "tool_calls": tool_calls, "llm_calls": llm.calls,
                                  "seconds": round(time.monotonic() - t0, 2)})

    try:
        while True:
            allow_tools = rounds < settings.chat_max_rounds
            resp = call(schemas if allow_tools else None)
            if resp.tool_calls and allow_tools:
                rounds += 1
                if tool_calls + len(resp.tool_calls) > settings.chat_max_tool_calls:
                    raise _CapHit("tool_calls")
                messages.append({"role": "assistant", "content": resp.content or "", "tool_calls": [
                    {"id": tc.id, "type": "function", "function": {"name": tc.name, "arguments": json.dumps(tc.arguments)}}
                    for tc in resp.tool_calls]})
                for tc in resp.tool_calls:
                    tool_calls += 1
                    step = {"round": rounds, "tool": tc.name, "args": tc.arguments}
                    try:
                        if tc.name not in CHAT_TOOLS:
                            raise KeyError(f"unknown tool {tc.name}")
                        out = run_tool(tc.name, store, facts, tc.arguments)
                        content = json.dumps(_compact(out, settings.chat_max_rows), ensure_ascii=False)
                        step["ok"] = True
                    except (ValueError, KeyError, TypeError) as exc:
                        content = json.dumps({"error": str(exc)[:200]})
                        step["ok"] = False
                        step["error"] = str(exc)[:200]
                    steps.append(step)
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": content})
                continue

            v = validate(resp.content or "", facts, question)
            if v.ok:
                return result(v.text, "ok", used=v.used_facts)
            # one retry with the validator's complaints (D12)
            if llm.calls >= settings.chat_max_llm_calls:
                break
            messages.append({"role": "assistant", "content": resp.content or ""})
            messages.append({"role": "user", "content":
                             "Your answer broke the number rules: " + "; ".join(v.errors[:5]) +
                             ". Rewrite it. Cite every number only as a {fN} placeholder from the tool results above."})
            retry = call(None)
            v2 = validate(retry.content or "", facts, question)
            if v2.ok:
                return result(v2.text, "ok", used=v2.used_facts)
            break
        return result(raw_facts_fallback(facts), "fallback",
                      "The model's wording failed the number check twice, so here are the exact figures instead.",
                      used=[f["id"] for f in facts.as_list()])
    except GuardBlocked as blocked:
        hit = blocked.hit
        if hit.source == "user":
            msg = (f"I stopped this request before sending anything: your message contained a {hit.label}. "
                   "Please rephrase without it.")
        else:
            msg = (f"I stopped this request before sending anything: a {hit.label} was detected in the data "
                   "(redaction gap, logged for fixing).")
        return result(msg, "blocked", msg, blocked={"type": hit.pii_type, "label": hit.label, "source": hit.source})
    except _CapHit as cap:
        found = raw_facts_fallback(facts) if len(facts) else "No figures were found yet."
        msg = ("I couldn't finish this in one step. Here is what I found so far:\n\n" + found +
               "\n\nTry narrowing the question to one month or one category.")
        return result(msg, "cap", f"Stopped at the {cap.which.replace('_', ' ')} limit.",
                      used=[f["id"] for f in facts.as_list()])
    except LLMError as exc:
        found = raw_facts_fallback(facts) if len(facts) else ""
        msg = "The language model is unavailable right now." + (f" Figures found:\n\n{found}" if found else "")
        return result(msg, "error", str(exc), used=[f["id"] for f in facts.as_list()])
