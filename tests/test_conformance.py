"""Design conformance (status.md D2-D23, 2b-2e, R-A1..R-A8; architecture-diagrams.pdf).

One test (or more) per architectural rule that is not already covered in a module's own tests.
Each test names the rule it guards.
"""
import asyncio
import json
import logging
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fastmcp import Client

from fincore.agent import run_chat_turn, run_overview_turn
from fincore.categorize_llm import categorize_unknown, merchant_key
from fincore.config import Settings
from fincore.ingest_gate import ingest_pdf
from fincore.llm.client import LLMResponse, ToolCall
from fincore.models import AccountKind, Direction, Statement, Transaction
from fincore.pipeline import ingest_statement
from fincore.profile import Profile
from fincore.sample_data import SAMPLE_PROFILE, generate, load_sample
from fincore.sandbox import InProcessSandbox
from fincore.server.app import create_app
from fincore.server.mcp_server import build_mcp
from fincore.server.sessions import Session, SessionManager
from fincore.store import Store
from helpers import make_pdf

ROOT = Path(__file__).resolve().parents[1]


def _hosted_settings(tmp_path, **kw):
    return Settings(_env_file=None, deploy_mode="hosted", data_dir=tmp_path, profile_path=tmp_path / "none.toml",
                    sandbox_mode="off", **kw)


# ---------------------------------------------------------------- D21 / R-A1: per-session DB + token map
def test_d21_hosted_sessions_have_separate_db_and_token_map(tmp_path):
    mgr = SessionManager(_hosted_settings(tmp_path))
    a, b = mgr.get("sid-a"), mgr.get("sid-b")
    assert a.store is not b.store and a.store.token_map is not b.store.token_map
    load_sample(a.store)
    assert a.store.token_map.tokens and not b.store.token_map.tokens
    assert a.store.transactions() and not b.store.transactions()
    # same raw value in two sessions does not share numbering state across them
    b.store.token_map.token("PERSON", "SOMEONE ELSE")
    assert "PERSON:SOMEONE ELSE" not in a.store.token_map.tokens
    assert mgr.get("sid-a").store is a.store  # same visitor keeps their own DB


def test_d21_local_mode_keeps_one_file(tmp_path):
    s = Settings(_env_file=None, deploy_mode="local", data_dir=tmp_path, profile_path=tmp_path / "none.toml")
    mgr = SessionManager(s)
    assert mgr.get("x").store is mgr.get("y").store
    assert (tmp_path / "local.db").exists()


def test_d21_api_visitors_never_see_each_others_data(tmp_path):
    app = create_app(_hosted_settings(tmp_path))
    with TestClient(app, base_url="https://testserver") as a, TestClient(app, base_url="https://testserver") as b:
        a.post("/api/sample")
        assert a.get("/api/statements").json()["statements"]
        assert b.get("/api/statements").json()["statements"] == []
        tx = b.post("/api/tools/get_transactions", json={}).json()
        assert int(tx["matched"]["value"]) == 0 and tx["transactions"] == []


# ---------------------------------------------------------------- R-A3: remote MCP parked
def test_ra3_hosted_has_no_remote_mcp_by_default(tmp_path):
    app = create_app(_hosted_settings(tmp_path))
    assert not any(getattr(r, "path", "") == "/mcp" for r in app.routes)
    local = Settings(_env_file=None, deploy_mode="local", data_dir=tmp_path, profile_path=tmp_path / "none.toml")
    assert local.mcp_http_enabled and not _hosted_settings(tmp_path).mcp_http_enabled


# ---------------------------------------------------------------- D20: one ingest gate for every source
def test_d20_every_source_goes_through_ingest_pdf(tmp_path, monkeypatch):
    import fincore.gmail as gmail
    import fincore.server.app as app_mod
    calls = []
    real = ingest_pdf

    def spy(*a, **k):
        calls.append(k.get("source", "upload") if "source" in k else a[1])
        return real(*a, **k)

    monkeypatch.setattr(app_mod, "ingest_pdf", spy)
    monkeypatch.setattr(gmail, "ingest_pdf", spy)
    with TestClient(create_app(Settings(_env_file=None, deploy_mode="local", data_dir=tmp_path,
                                        profile_path=tmp_path / "none.toml", sandbox_mode="off"))) as c:
        _, text = generate()[0]
        c.post("/api/upload", files=[("files", ("s.txt", text.encode(), "text/plain"))])
    assert len(calls) == 1
    from test_gmail import PROFILE, FakeGmailService
    svc = FakeGmailService({"m1": ("statements@demobank.example", [("s.pdf", make_pdf(generate()[1][1]))])})
    gmail.sync(svc, Store(), PROFILE, InProcessSandbox(), Settings(_env_file=None), since=__import__('datetime').date(2026, 1, 1),
               dry_run=False, confirm_ids=["m1"])
    assert len(calls) == 2


def test_d20_nothing_else_enters_the_pipeline_directly():
    """Only the gate (and the trusted synthetic sample loader) may call into the pipeline."""
    allowed = {"ingest_statement(": {"pipeline.py", "ingest_gate.py"},
               "ingest_text(": {"pipeline.py", "sample_data.py"},
               "parse_text(": {"pipeline.py", "sandbox_worker.py", "base.py", "__init__.py"}}
    for needle, files in allowed.items():
        users = {p.name for p in (ROOT / "fincore").rglob("*.py") if needle in p.read_text(encoding="utf-8")}
        assert users <= files, (needle, users - files)


def test_d22_local_subprocess_worker_has_no_network():
    code = ("import sys; sys.path.insert(0, %r); from fincore.sandbox_worker import deny_network; deny_network();"
            "import socket\ntry:\n socket.create_connection(('example.com', 80))\nexcept OSError:\n print('blocked')"
            % str(ROOT))
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == "blocked"


# ---------------------------------------------------------------- password helper never leaves the machine
def test_password_never_reaches_sandbox_logs_mcp_or_llm(store, settings, caplog):
    caplog.set_level(logging.DEBUG)
    _, text = generate()[1]
    seen = []

    class Recording(InProcessSandbox):
        def parse(self, payload, kind):
            seen.append(payload)
            return super().parse(payload, kind)

    profile = Profile(names=["Asha Verma"], pan="ABCPV1234K")
    res = ingest_pdf(store, "s.pdf", make_pdf(text, password="ABCPV1234K"), profile, Recording(), settings)
    assert res.status == "added"
    assert all(b"ABCPV1234K" not in p for p in seen)
    assert "ABCPV1234K" not in caplog.text
    assert all("ABCPV1234K" not in t.description for t in store.transactions())

    async def schemas():
        sess = Session("t", store, profile)
        async with Client(build_mcp(settings, lambda: sess, local_stdio=True)) as c:
            return json.dumps([t.input_schema for t in await c.list_tools()])
    assert "password" not in asyncio.run(schemas()).lower()


# ---------------------------------------------------------------- D19: agent is an MCP client; internal mount
def test_d19_public_mcp_never_lists_app_only_tools(settings, sample_store):
    sess = Session("t", sample_store, SAMPLE_PROFILE)

    async def names(**kw):
        async with Client(build_mcp(settings, lambda: sess, **kw)) as c:
            return {t.name for t in await c.list_tools()}
    public = asyncio.run(names())
    internal = asyncio.run(names(facts_provider=lambda: None, internal=True))
    app_only = {"render_chart", "generate_savings_report", "sync_gmail_statements"}
    assert not public & app_only
    assert {"render_chart", "generate_savings_report"} <= internal and public < internal
    assert "ingest_statements" not in internal  # ingest is never an MCP tool (F6)


def test_ra5_agent_gmail_tool_cannot_import(settings, sample_store):
    """R-A5: the in-app agent may only list Gmail candidates; importing needs the UI confirm step."""
    sess = Session("t", sample_store, SAMPLE_PROFILE)

    async def schema():
        async with Client(build_mcp(settings, lambda: sess, facts_provider=lambda: None, internal=True)) as c:
            tools = {t.name: t for t in await c.list_tools()}
            return tools.get("sync_gmail_statements")
    tool = asyncio.run(schema())
    assert tool is not None
    props = json.dumps(tool.input_schema)
    assert "dry_run" not in props and "confirm" not in props
    hosted = settings.model_copy(update={"deploy_mode": "hosted"})

    async def hosted_names():
        async with Client(build_mcp(hosted, lambda: sess, facts_provider=lambda: None, internal=True)) as c:
            return {t.name for t in await c.list_tools()}
    assert "sync_gmail_statements" not in asyncio.run(hosted_names())


def test_gmail_import_requires_confirmed_ids(store):
    from fincore import gmail
    from test_gmail import PROFILE, FakeGmailService
    svc = FakeGmailService({"m1": ("statements@demobank.example", [("s.pdf", make_pdf(generate()[1][1]))])})
    out = gmail.sync(svc, store, PROFILE, InProcessSandbox(), Settings(_env_file=None), since=__import__('datetime').date(2026, 1, 1), dry_run=False,
                     confirm_ids=[])
    assert not store.transactions() and not any(r.get("status") == "added" for r in out.get("results", []))


# ---------------------------------------------------------------- D11 / R-A7: caps also bind the overview turn
def test_ra7_overview_turn_obeys_caps(sample_store, settings, scripted):
    loop = [LLMResponse(None, [ToolCall(f"c{i}", "list_data_coverage", {})]) for i in range(10)]
    res = run_overview_turn(sample_store, scripted(loop), settings)
    assert res.counts["llm_calls"] <= settings.chat_max_llm_calls
    assert res.counts["rounds"] <= settings.chat_max_rounds and res.counts["tool_calls"] <= settings.chat_max_tool_calls


# ---------------------------------------------------------------- 2c: tokens become real names locally only
def _stmt(file_id, account_id, kind, rows):
    import datetime
    from decimal import Decimal
    return Statement(file_id=file_id, account_id=account_id, account_kind=kind, institution="Demo",
                     period_start=datetime.date(2026, 6, 1), period_end=datetime.date(2026, 6, 30),
                     opening_balance=None, closing_balance=None,
                     transactions=[Transaction(account_id, kind, datetime.date(2026, 6, d), desc, Decimal(amt),
                                               Direction.DEBIT, file_id) for d, desc, amt in rows])


def test_names_revealed_locally_but_llm_sees_tokens(store, settings, scripted):
    stmt = _stmt("f1", "SAV_1", AccountKind.SAVINGS, [(3, "NEFT-HDFC0001234-RAVI KUMAR-RENT", "5000")])
    ingest_statement(store, stmt, Profile())
    tok = store.transactions()[0].description
    m = re.search(r"\[PERSON_\d+\]", tok)
    assert m, tok
    # the model must have seen the token in a tool result this turn (output guard: no invented tokens)
    llm = scripted([LLMResponse(None, [ToolCall("t1", "get_transactions", {"search": m.group(0)})]),
                    LLMResponse(f"You paid {m.group(0)} for rent.")])
    res = run_chat_turn(store, llm, "who did I pay?", settings)
    assert "Ravi Kumar" in res.answer
    assert "RAVI" not in json.dumps(res.trace).upper()


# ---------------------------------------------------------------- D6: categorise fallback
def test_d6_unique_unknown_merchants_asked_once_and_cached(store, scripted):
    rows = [(2, "POS 4411 BLUE LOTUS BLR", "250"), (9, "POS 4411 BLUE LOTUS BLR", "250"),
            (12, "IMPS-RAVI KUMAR-LOAN", "250"), (15, "ZXQ HOLDINGS 99812", "250"),
            (16, "POS 4411 GREEN LEAF CAFE BLR", "90")]  # shop word: categorised in code, never asked
    ingest_statement(store, _stmt("f2", "CARD_1", AccountKind.CARD, rows), Profile())
    llm = scripted([LLMResponse(json.dumps({"BLUE LOTUS BLR": "Food & Dining", "ZXQ HOLDINGS": "unknown"}))])
    res = categorize_unknown(store, llm)
    assert res.asked == 2 and res.updated == 2
    sent = json.dumps(llm.requests[0]["messages"])
    assert "RAVI" not in sent.upper() and "4411" not in sent  # persons and digits never sent
    cats = {t.description: (t.category, t.category_source) for t in store.transactions()}
    assert ("Food & Dining", "ai_suggested") in cats.values()
    assert cats["POS 4411 GREEN LEAF CAFE BLR"] == ("Food & Dining", "rule")
    assert "GREEN LEAF" not in sent
    again = categorize_unknown(store, scripted([]))  # cached: no second LLM call (ScriptedLLM would raise)
    assert again.asked == 0
    assert merchant_key("IMPS-[PERSON_1]-LOAN") is None


def test_d6_categorize_failure_leaves_rows_uncategorised(store):
    from fincore.llm.client import LLMError

    class Down:
        model = "down"

        def chat(self, *a, **k):
            raise LLMError("HTTP 503")
    ingest_statement(store, _stmt("f3", "CARD_1", AccountKind.CARD, [(2, "MYSTERY SHOP", "10")]), Profile())
    res = categorize_unknown(store, Down())
    assert res.status == "error" and store.transactions()[0].category == "Uncategorised"


# ---------------------------------------------------------------- D23: panel shows provider + model, no keys
def test_d23_trace_shows_model_never_keys(sample_store, settings, monkeypatch):
    import httpx
    from fincore.llm.pool import PooledClient, ProviderPool, Route
    monkeypatch.setenv("KEY_T", "sk-live-very-secret-1")
    pool = ProviderPool([Route("t", "https://t.test/v1", "m1", "KEY_T")],
                        transport=httpx.MockTransport(lambda r: httpx.Response(
                            200, json={"choices": [{"message": {"content": "Hi."}}]})))
    res = run_chat_turn(sample_store, PooledClient(pool), "how am I doing?", settings)
    assert res.model == "t:m1" and res.trace[0]["model"] == "t:m1"
    assert "sk-live" not in json.dumps(res.to_dict())


def test_d23_pool_state_persists_locally(tmp_path, monkeypatch):
    import httpx
    from fincore.llm.pool import PooledClient, ProviderPool, Route
    monkeypatch.setenv("KEY_T", "k")
    ok = httpx.MockTransport(lambda r: httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]}))
    p1 = ProviderPool([Route("t", "https://t.test/v1", "m", "KEY_T", daily_limit=10)], transport=ok,
                      state_path=tmp_path / "pool.db")
    PooledClient(p1).chat([{"role": "user", "content": "a"}])
    p2 = ProviderPool([Route("t", "https://t.test/v1", "m", "KEY_T", daily_limit=10)], transport=ok,
                      state_path=tmp_path / "pool.db")
    assert p2.routes[0].used == 1
    import sqlite3  # only usage fields are written; keys are never stored
    row = sqlite3.connect(tmp_path / "pool.db").execute("SELECT state FROM route_state").fetchone()[0]
    assert set(json.loads(row)) == {"used", "limit", "reset_at", "cooling_until", "window_start"}


# ---------------------------------------------------------------- 2c: ~8k-token turn budget
def test_typical_turn_prompt_stays_under_8k_tokens(sample_store, settings):
    from fincore.eval_questions import QUESTIONS
    from fincore.llm.fake import FakeLLM
    for q in QUESTIONS[:3]:
        res = run_chat_turn(sample_store, FakeLLM(), q, settings)
        biggest = max(len(json.dumps(e["request"])) for e in res.trace if e.get("request"))
        assert biggest / 4 < 8000, (q, biggest)


# ---------------------------------------------------------------- secrets hygiene
def test_no_secrets_or_real_data_tracked():
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    bad = [f for f in tracked if f.endswith((".pdf", ".env", "token.json", "credentials.json", ".local.toml", ".db"))
           or f == ".env"]
    assert not bad, bad
