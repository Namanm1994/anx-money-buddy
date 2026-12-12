"""D20: one gate for every file; decrypt locally; parse in the sandbox; validate rows coming back."""
import pytest

from fincore.ingest_gate import GateRejected, gate, ingest_pdf
from fincore.profile import Profile
from fincore.sample_data import generate
from fincore.sandbox import (InProcessSandbox, LocalSubprocessSandbox, ParseSandbox, SandcoverySandbox,
                             make_sandbox)
from fincore.serialize import SandboxOutputError, statement_from_dict
from helpers import make_pdf

MB = 1024 * 1024


def test_gate_checks():
    assert gate("a.pdf", b"%PDF-1.7 ...", MB) == "pdf"
    assert gate("a.csv", b"date,description", MB) == "csv"
    for name, data in [("a.pdf", b"not a pdf"), ("a.exe", b"MZ"), ("a.txt", b""), ("a.txt", b"x" * (MB + 1)),
                       ("a.jpg", b"%PDF-1.7"), ("a.txt", b"ab\x00cd")]:
        with pytest.raises(GateRejected):
            gate(name, data, MB)


class RecordingSandbox(ParseSandbox):
    """Proves the sandbox only ever receives decrypted bytes, never a password."""
    def __init__(self):
        self.payloads = []

    def parse(self, payload, kind):
        self.payloads.append((payload, kind))
        return InProcessSandbox().parse(payload, kind)


def test_sandbox_receives_decrypted_pdf_only(store, settings):
    from pypdf import PdfReader
    import io
    _, text = generate()[1]
    profile = Profile(names=["Asha Verma"], pan="ABCPV1234K")
    sb = RecordingSandbox()
    res = ingest_pdf(store, "s.pdf", make_pdf(text, password="ABCPV1234K"), profile, sb, settings)
    assert res.status == "added", res.error
    payload, kind = sb.payloads[0]
    assert kind == "pdf" and not PdfReader(io.BytesIO(payload)).is_encrypted
    assert b"ABCPV1234K" not in payload  # password is not passed along


def test_local_subprocess_sandbox(store, settings):
    name, text = generate()[0]
    res = ingest_pdf(store, "card.pdf", make_pdf(text), Profile(), LocalSubprocessSandbox(), settings)
    assert res.status == "added" and res.reconciled, res.error
    bad = ingest_pdf(store, "x.txt", b"hello", Profile(), LocalSubprocessSandbox(), settings)
    assert bad.error == "Unsupported statement format."


def test_default_backend_is_remote_and_fails_clearly_when_unconfigured(store, settings):
    s = settings.model_copy(update={"sandbox_mode": "remote"})
    sb = make_sandbox(s)
    assert isinstance(sb, SandcoverySandbox)
    res = ingest_pdf(store, "a.txt", generate()[0][1].encode(), Profile(), sb, s)
    assert res.status == "error" and "not configured" in res.error


def test_sandbox_output_is_revalidated():
    good = {"account_id": "SAV_1", "account_kind": "savings", "period_start": "2026-06-01",
            "period_end": "2026-06-30", "rows": [{"date": "2026-06-02", "description": "x", "amount": "5",
                                                   "direction": "debit"}]}
    assert len(statement_from_dict(good, "f").transactions) == 1
    for bad in ({**good, "account_kind": "crypto"},
                {**good, "rows": [{**good["rows"][0], "amount": "-5"}]},
                {**good, "rows": [{**good["rows"][0], "direction": "sideways"}]},
                {**good, "rows": "lots"}):
        with pytest.raises(SandboxOutputError):
            statement_from_dict(bad, "f")


def test_sandbox_mode_mapping(settings):
    assert isinstance(make_sandbox(settings.model_copy(update={"sandbox_mode": "local-subprocess"})),
                      LocalSubprocessSandbox)
    assert isinstance(make_sandbox(settings.model_copy(update={"sandbox_mode": "off"})), InProcessSandbox)
    assert isinstance(make_sandbox(settings.model_copy(update={"sandbox_mode": "remote"})), SandcoverySandbox)
