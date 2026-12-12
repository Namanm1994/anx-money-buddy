import io
from datetime import date

import pytest

from fincore.pipeline import ingest_bytes
from fincore.profile import Profile, candidate_passwords, load_profile
from fincore.sample_data import generate


def _pdf(text: str, password: str | None = None) -> bytes:
    fpdf = pytest.importorskip("fpdf")
    from pypdf import PdfReader, PdfWriter
    pdf = fpdf.FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=7)
    for line in text.splitlines():
        pdf.cell(0, 3.2, line.replace("₹", "Rs"), new_x="LMARGIN", new_y="NEXT")
    raw = bytes(pdf.output())
    if not password:
        return raw
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(raw)))
    w.encrypt(password)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


PROFILE = Profile(names=["Asha Verma"], dob=date(1990, 4, 17), pan="ABCPV1234K", card_last4=["9012"],
                  password_templates={"Demo Bank": ["{first4_upper}{dob_ddmm}"]})


def test_candidate_passwords_order_and_dedupe():
    c = candidate_passwords(PROFILE, "Demo Bank")
    assert c[0] == "ASHA1704" and len(c) == len(set(c))
    assert "ABCPV1234K" in c and "asha9012" in c
    assert repr(PROFILE).count("ABCPV") == 0  # never printed


def test_encrypted_pdf_roundtrip(store):
    name, text = generate()[1]
    data = _pdf(text, password="ASHA1704")
    res = ingest_bytes(store, name + ".pdf", data, PROFILE, institution_hint="Demo Bank")
    assert res.status == "added" and res.reconciled, res.error
    assert res.transactions > 10


def test_wrong_password_is_reported_without_details(store):
    name, text = generate()[0]
    res = ingest_bytes(store, "x.pdf", _pdf(text, password="nope-not-derivable"), PROFILE)
    assert res.status == "error" and "password patterns" in res.error


def test_load_profile(tmp_path):
    p = tmp_path / "profile.local.toml"
    p.write_text('[profile]\nnames=["A B"]\ndob="1990-01-02"\n[passwords]\ndefault=["{dob_ddmmyyyy}"]\n[gmail]\nsenders=["s@x.example"]\n')
    prof = load_profile(p)
    assert prof.dob == date(1990, 1, 2) and prof.gmail_senders == ["s@x.example"]
    assert "02011990" in candidate_passwords(prof)
    assert load_profile(tmp_path / "missing.toml").names == []
