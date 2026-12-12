"""Leak test (status.md Must): planted PII never reaches storage, tool output or LLM payloads."""
import json

import pytest

from fincore.agent import run_chat_turn
from fincore.facts import FactSheet
from fincore.guard import GuardBlocked, OutboundGuard
from fincore.llm.fake import FakeLLM
from fincore.redact import Redactor, TokenMap
from fincore.report import generate_savings_report
from fincore.sample_data import PLANTED_PII, SAMPLE_PROFILE
from fincore.store import Store
from fincore.tools import TOOLS, run_tool

QUESTIONS = ["Where am I leaking money?", "Which subscriptions overlap?", "Why did spending jump in October?",
             "Show me transactions to people", "How is my portfolio doing?"]


def _assert_clean(blob: str):
    low = blob.lower()
    for value in PLANTED_PII:
        assert value.lower() not in low, f"leaked planted value ({len(value)} chars)"


def test_stored_descriptions_are_redacted(sample_store):
    _assert_clean(json.dumps([t.description for t in sample_store.transactions()]))


def test_tool_outputs_are_clean(sample_store):
    args = {"compare_periods": {"month_a": "2026-09", "month_b": "2026-10"}, "project_savings": {"monthly_amount": 5000}}
    for name in TOOLS:
        out = run_tool(name, sample_store, FactSheet(), args.get(name, {}))
        _assert_clean(json.dumps(out, default=str))
    for cat in ("Transfer to person", "Uncategorised", "Rent", "Income"):
        _assert_clean(json.dumps(run_tool("get_transactions", sample_store, FactSheet(), {"category": cat, "limit": 50})))


def test_llm_payloads_are_clean(sample_store, settings):
    for q in QUESTIONS:
        res = run_chat_turn(sample_store, FakeLLM(), q, settings, SAMPLE_PROFILE.names)
        assert res.status == "ok", (q, res.notice)
        _assert_clean(json.dumps([e["request"] for e in res.trace]))
    rep = generate_savings_report(sample_store, FakeLLM(), SAMPLE_PROFILE.names, use_cache=False)
    assert rep.status == "ok"
    _assert_clean(json.dumps([e["request"] for e in rep.trace]))


def test_tokens_are_stable_and_typed():
    r = Redactor(TokenMap())
    a = r.redact("UPI/612311112222/PRIYA SHAH/priya@oksbi/Dinner")
    b = r.redact("UPI/612399998888/PRIYA SHAH/priya@oksbi/Lunch")
    assert a.startswith("UPI/[REF]/[PERSON_1]/[UPI_1]") and b.startswith("UPI/[REF]/[PERSON_1]/[UPI_1]")
    assert r.redact("UPI/612311112222/SPOTIFY/spotify@ybl/Payment") == "UPI/[REF]/SPOTIFY/spotify@ybl/Payment"


def test_utr_is_ref_not_account():
    r = Redactor(TokenMap())
    assert r.redact("IMPS REF 612345678901") == "IMPS REF [REF]"
    assert r.redact("A/C 50100234567890 CREDIT") == "A/C [ACCT_1] CREDIT"


def test_token_map_persists_across_store_instances(tmp_path):
    path = tmp_path / "s.db"
    s1 = Store(path)
    tok = s1.token_map.token("UPI", "x@oksbi")
    s1.save_token_map()
    s1.close()
    s2 = Store(path)
    assert s2.token_map.token("UPI", "x@oksbi") == tok
    assert s2.token_map.token("UPI", "y@oksbi") != tok


def test_guard_blocks_pan_after_newline_in_tool_json():
    g = OutboundGuard()
    with pytest.raises(GuardBlocked) as e:
        g.check_messages([{"role": "tool", "content": json.dumps({"x": "line\nABCDE1234F"})}])
    assert e.value.hit.pii_type == "PAN" and e.value.hit.source == "pipeline"


def test_guard_blocks_own_name_and_marks_user_source():
    g = OutboundGuard(["Asha Verma"])
    with pytest.raises(GuardBlocked) as e:
        g.check_messages([{"role": "user", "content": "I am asha verma", "_origin": "user"}])
    assert e.value.hit.pii_type == "NAME" and e.value.hit.source == "user"


def test_guard_allows_tokens_and_formatted_amounts():
    g = OutboundGuard(["Asha Verma"])
    g.check_messages([{"role": "tool", "content": "UPI/[REF]/[PERSON_1]/[UPI_2] ₹1,20,000.00 CARD_9012 2026-10-01"}])


def test_user_pii_in_chat_is_blocked_before_sending(sample_store, settings, scripted):
    llm = scripted([])
    res = run_chat_turn(sample_store, llm, "my upi is asha@okicici, what did I spend?", settings)
    assert res.status == "blocked" and res.blocked["type"] == "UPI" and res.blocked["source"] == "user"
    assert llm.requests == []
    assert res.trace[0]["status"] == "blocked"
