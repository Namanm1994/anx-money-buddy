import base64
from datetime import date

import pytest

from fincore import gmail
from fincore.profile import Profile
from fincore.sample_data import generate
from fincore.sandbox import InProcessSandbox
from helpers import make_pdf


class _Exec:
    def __init__(self, value):
        self.value = value

    def execute(self):
        return self.value


class FakeGmailService:
    """Mimics service.users().messages().list/get(...) and .attachments().get(...).execute()."""

    def __init__(self, data):
        self.data = data  # message id -> (sender, [(filename, bytes)])
        self.queries = []

    def users(self):
        return self

    def messages(self):
        return self

    def attachments(self):
        return _Attachments(self.data)

    def list(self, userId, q, maxResults):
        self.queries.append(q)
        return _Exec({"messages": [{"id": k} for k in self.data]})

    def get(self, userId, id, format=None):
        sender, files = self.data[id]
        parts = [{"filename": f, "body": {"attachmentId": f"att-{i}", "size": len(b)}} for i, (f, b) in enumerate(files)]
        return _Exec({"payload": {"headers": [{"name": "From", "value": f"Bank <{sender}>"},
                                              {"name": "Date", "value": "Mon, 1 Dec 2026"}],
                                  "parts": [{"mimeType": "text/plain", "body": {}}] + parts}})


class _Attachments:
    def __init__(self, data):
        self.data = data

    def get(self, userId, messageId, id):
        _, files = self.data[messageId]
        return _Exec({"data": base64.urlsafe_b64encode(files[int(id.split("-")[1])][1]).decode()})


PROFILE = Profile(gmail_senders=["statements@demobank.example"])


def test_query_uses_allowlist_only():
    q = gmail.build_query(["statements@demobank.example", "bad sender; drop"], date(2026, 6, 1))
    assert q == "from:(statements@demobank.example) subject:(statement) has:attachment filename:pdf after:2026/06/01"
    with pytest.raises(gmail.GmailNotConfigured):
        gmail.build_query([], date(2026, 6, 1))


def test_dry_run_then_import_then_skip_seen(store, settings):
    text = make_pdf(generate()[1][1])
    svc = FakeGmailService({"m1": ("statements@demobank.example", [("Asha_Verma_Jun.pdf", text)])})
    dry = gmail.sync(svc, store, PROFILE, InProcessSandbox(), settings, date(2026, 6, 1), dry_run=True)
    assert dry["candidates"][0]["files"][0]["name"] == "statement-1.pdf"  # real filename (has a name) hidden
    out = gmail.sync(svc, store, PROFILE, InProcessSandbox(), settings, date(2026, 6, 1), dry_run=False, confirm_ids=["m1"])
    assert out["results"][0]["status"] == "added"
    assert gmail.sync(svc, store, PROFILE, InProcessSandbox(), settings, date(2026, 6, 1), dry_run=True)["candidates"] == []
    assert svc.queries[0].startswith("from:(statements@demobank.example)")


def test_failed_parse_is_not_marked_seen(store, settings):
    svc = FakeGmailService({"m2": ("statements@demobank.example", [("a.pdf", b"garbage")])})
    out = gmail.sync(svc, store, PROFILE, InProcessSandbox(), settings, date(2026, 6, 1), dry_run=False)
    assert out["results"][0]["status"] == "error"
    assert not store.seen_message("m2")


def test_no_profile_senders_uses_built_in_bank_domains():
    senders = gmail.allowed_senders(Profile())
    assert {"icicibank.com", "icici.bank.in", "hdfcbank.net", "axis.bank.in", "ubi.bank.in"} <= set(senders)
    q = gmail.build_query(senders, date(2026, 6, 1))
    assert q.startswith("from:(icicibank.com OR icici.bank.in OR ") and " subject:(statement) " in q
    # profile senders override; invalid entries never reach the query
    assert gmail.allowed_senders(Profile(gmail_senders=["x@mybank.example", "a b"])) == ["x@mybank.example"]
    assert gmail.allowed_senders(Profile(gmail_senders=["from:(evil)"])) == list(gmail.DEFAULT_SENDERS)


@pytest.mark.parametrize("addr,ok", [
    ("estatement@icicibank.com", True), ("alerts@mail.hdfcbank.net", True),
    ("icicibank.com@evil.example", False), ("x@noticicibank.com", False), ("x@icicibank.com.evil.example", False),
])
def test_sender_domain_check(addr, ok):
    assert gmail.sender_allowed(addr, list(gmail.DEFAULT_SENDERS)) is ok


def test_institution_hint_from_sender():
    assert gmail.institution_for("Statements@ICICIBANK.com") == "ICICI Bank"
    assert gmail.institution_for("emailstatements.cc@hdfcbank.net") == "HDFC Bank"
    assert gmail.institution_for("x@other.example") is None
    assert gmail.institution_for("x@other.example", {"x@other.example": "Demo Bank"}) == "Demo Bank"


def test_spoofed_from_and_unsupported_are_marked_seen(store, settings):
    svc = FakeGmailService({"m3": ("billing@evil.example", [("s.pdf", b"x")]),
                            "m4": ("statements@demobank.example", [("s.txt.pdf", make_pdf("hello, not a statement"))])})
    dry = gmail.sync(svc, store, PROFILE, InProcessSandbox(), settings, date(2026, 6, 1), dry_run=True)
    assert [c["message_id"] for c in dry["candidates"]] == ["m4"] and store.seen_message("m3")
    out = gmail.sync(svc, store, PROFILE, InProcessSandbox(), settings, date(2026, 6, 1), dry_run=False)
    assert out["results"][0]["status"] == "error" and store.seen_message("m4")


def test_hint_from_sender_domain_unlocks_bank_password(store, settings, monkeypatch):
    seen = {}

    def fake_ingest(store_, name, data, profile, sandbox, settings_, source, institution_hint):
        seen["hint"] = institution_hint
        from fincore.ingest_gate import IngestResult
        return IngestResult(file_id="f", status="added")

    monkeypatch.setattr(gmail, "ingest_pdf", fake_ingest)
    svc = FakeGmailService({"m5": ("estatement@icicibank.com", [("s.pdf", b"%PDF")])})
    gmail.sync(svc, store, Profile(), InProcessSandbox(), settings, date(2026, 6, 1), dry_run=False)
    assert seen["hint"] == "ICICI Bank" and store.seen_message("m5")


def test_lookback_defaults_agree():
    import inspect
    from fincore.server.app import GmailSyncIn
    assert gmail.DEFAULT_LOOKBACK_DAYS == 90
    assert GmailSyncIn().since_days == gmail.DEFAULT_LOOKBACK_DAYS
    assert GmailSyncIn(since_days=gmail.MAX_LOOKBACK_DAYS).since_days == 730
    from fincore.server import mcp_server
    assert "since_days: int = 90" in inspect.getsource(mcp_server)


def test_archive_token_renames_and_never_deletes(tmp_path):
    tok = tmp_path / "token.json"
    tok.write_text("{}", encoding="utf-8")
    moved = gmail.archive_token(tok)
    assert not tok.exists() and moved.exists() and moved.read_text(encoding="utf-8") == "{}"
    assert moved.name.startswith("token.") and moved.name.endswith(".bak.json")
    assert gmail.archive_token(tok) is None  # nothing saved: nothing to set aside


def test_switch_account_only_on_the_search_step():
    import inspect
    from fincore.server import app as app_mod
    src = inspect.getsource(app_mod)
    assert "choose_account=body.switch_account and body.dry_run" in src
