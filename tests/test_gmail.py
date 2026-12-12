import base64
from datetime import date

import pytest

from fincore import gmail
from fincore.profile import Profile
from fincore.sample_data import generate
from fincore.sandbox import LocalSandbox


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


class _TextSandbox(LocalSandbox):
    """Attachments in this test are synthetic text, not real PDFs."""

    def parse(self, filename, data, profile, institution_hint=None):
        return super().parse("statement.txt", data, profile, institution_hint)


PROFILE = Profile(gmail_senders=["statements@demobank.example"])


def test_query_uses_allowlist_only():
    q = gmail.build_query(["statements@demobank.example", "bad sender; drop"], date(2026, 6, 1))
    assert q == "from:(statements@demobank.example) has:attachment filename:pdf after:2026/06/01"
    with pytest.raises(gmail.GmailNotConfigured):
        gmail.build_query([], date(2026, 6, 1))


def test_dry_run_then_import_then_skip_seen(store):
    text = generate()[1][1].encode()
    svc = FakeGmailService({"m1": ("statements@demobank.example", [("Asha_Verma_Jun.pdf", text)])})
    dry = gmail.sync(svc, store, PROFILE, _TextSandbox(), date(2026, 6, 1), dry_run=True)
    assert dry["candidates"][0]["files"][0]["name"] == "statement-1.pdf"  # real filename (has a name) hidden
    out = gmail.sync(svc, store, PROFILE, _TextSandbox(), date(2026, 6, 1), dry_run=False, confirm_ids=["m1"])
    assert out["results"][0]["status"] == "added"
    assert gmail.sync(svc, store, PROFILE, _TextSandbox(), date(2026, 6, 1), dry_run=True)["candidates"] == []
    assert svc.queries[0].startswith("from:(statements@demobank.example)")


def test_failed_parse_is_not_marked_seen(store):
    svc = FakeGmailService({"m2": ("statements@demobank.example", [("a.pdf", b"garbage")])})
    out = gmail.sync(svc, store, PROFILE, _TextSandbox(), date(2026, 6, 1), dry_run=False)
    assert out["results"][0]["status"] == "error"
    assert not store.seen_message("m2")
