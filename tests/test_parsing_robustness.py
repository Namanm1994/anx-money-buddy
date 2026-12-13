"""ICICI/HDFC robustness through the real upload gate: multi-page PDFs with repeated letterheads,
AES-encrypted PDFs, zero-filled amount columns, summary-total cross-checks, and the OCR fallback
for scanned pages (local only). Fixtures are synthetic."""
import io
from decimal import Decimal

import pytest

from fincore import ocr
from fincore.extract import pdf_pages, strip_repeated_lines
from fincore.ingest_gate import ingest_pdf
from fincore.models import Direction
from fincore.parsers import parse_text
from fincore.pipeline import reconcile
from fincore.profile import Profile, candidate_passwords
from fincore.sandbox import InProcessSandbox, LocalSubprocessSandbox
from helpers import make_pdf
from test_indian_banks import HDFC_SAV

ICICI_DETAILED = """ICICI Bank Limited
Detailed Statement
Account Number : XXXXXXXX7731 - INR - Test User
Transactions List - Test User (INR) - 000000007731
S No. Value Date Transaction Date Cheque Number Transaction Remarks Withdrawal Amount (INR ) Deposit Amount (INR ) Balance (INR )
1 01/06/2026 01/06/2026 - UPI/615211112222/ZOMATO/zomato@hdfcb 649.00 0.00 49,351.00
ank/Pay
2 03/06/2026 03/06/2026 - NEFT-SBIN0001234-SALARY ACME 0.00 95,000.00 1,44,351.00
3 15/06/2026 15/06/2026 - ATM/CASH WDL/BLR 5,000.00 0.00 1,39,351.00
"""


def _pages_pdf(pages: list[str], password: str | None = None) -> bytes:
    fpdf = pytest.importorskip("fpdf")
    from pypdf import PdfReader, PdfWriter
    pdf = fpdf.FPDF()
    pdf.set_font("Helvetica", size=7)
    for text in pages:
        pdf.add_page()
        for line in text.splitlines():
            pdf.cell(0, 3.2, line, new_x="LMARGIN", new_y="NEXT")
    raw = bytes(pdf.output())
    if not password:
        return raw
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(raw)))
    w.encrypt(password, algorithm="AES-256")
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def test_icici_zero_filled_columns_use_the_nonzero_amount():
    st = parse_text(ICICI_DETAILED, "f1")
    assert [(t.amount, t.direction) for t in st.transactions] == [
        (Decimal("649.00"), Direction.DEBIT), (Decimal("95000.00"), Direction.CREDIT),
        (Decimal("5000.00"), Direction.DEBIT)]
    assert st.opening_balance == Decimal("50000.00")
    assert not any("guessed" in w for w in st.warnings)


def test_summary_totals_mismatch_is_flagged():
    dropped = HDFC_SAV.replace("02/06/26 UPI-SWIGGY-SWIGGY@ICICI-ICIC0DC0099- 0000615234567890 02/06/26 450.00 2,04,550.00\n", "")
    st = parse_text(dropped, "f2")
    assert any("statement summary says 17261.00" in w for w in st.warnings), st.warnings
    assert not any("SWIGGY" in w for w in st.warnings)  # warnings never carry narration text


def test_repeated_letterhead_is_stripped_from_later_pages_only():
    pages = ["HDFC BANK LIMITED\nA\n01/06/26 X 1.00 2.00", "HDFC BANK LIMITED\nB", "HDFC BANK LIMITED\nC"]
    out = strip_repeated_lines(pages)
    assert out[0].startswith("HDFC BANK LIMITED") and "HDFC" not in out[1] + out[2]


def test_multi_page_encrypted_hdfc_pdf_end_to_end(store, settings):
    lines = HDFC_SAV.splitlines()
    head, body = lines[:6], lines[6:]
    pages = ["\n".join(head + body[:4]), "\n".join(["HDFC BANK LIMITED", "Page No .: 2"] + body[4:9]),
             "\n".join(["HDFC BANK LIMITED", "Page No .: 3"] + body[9:])]
    profile = Profile(names=["Test User"], customer_ids=["98765432"])
    pdf = _pages_pdf(pages, password="98765432")
    res = ingest_pdf(store, "hdfc.pdf", pdf, profile, InProcessSandbox(), settings, institution_hint="HDFC Bank")
    assert res.status == "added", res.error
    assert res.format_id == "hdfc_savings" and res.transactions == 5 and res.reconciled is True, res.warnings


def test_customer_id_password_candidate():
    assert "98765432" in candidate_passwords(Profile(customer_ids=["98765432"]))


def test_ocr_line_grouping():
    items = [([[300, 10], [400, 10], [400, 30], [300, 30]], "450.00"),
             ([[10, 12], [100, 12], [100, 32], [10, 32]], "02/06/26"),
             ([[10, 60], [100, 60], [100, 80], [10, 80]], "next")]
    assert ocr.boxes_to_lines(items) == "02/06/26 450.00\nnext"


@pytest.mark.parametrize("url,ok", [("http://127.0.0.1:11434", True), ("http://localhost:11434", True),
                                    ("http://[::1]:11434", True), ("https://api.example.com", False),
                                    ("http://10.0.0.5:11434", False)])
def test_vlm_url_must_be_loopback(url, ok):
    assert ocr.is_loopback_url(url) is ok


def test_hosted_vlm_is_refused():
    with pytest.raises(ocr.OcrUnavailable):
        ocr.ollama_page(b"\x89PNG", "https://vlm.example.com", "x")


def _scan_pdf(lines: list[list[str]]) -> bytes:
    """An image-only PDF (no text layer), like a scanned statement."""
    pytest.importorskip("fpdf")
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("arial.ttf", 24)
    except OSError:
        font = ImageFont.load_default(size=24)
    img = Image.new("RGB", (1600, 60 + 44 * len(lines)), "white")
    draw = ImageDraw.Draw(img)
    xs = [40, 220, 820, 1060, 1300]
    for i, row in enumerate(lines):
        for j, cell in enumerate(row):
            draw.text((xs[j] if len(row) > 1 else 40, 30 + 44 * i), cell, fill="black", font=font)
    import fpdf
    pdf = fpdf.FPDF(orientation="L")
    pdf.add_page()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    pdf.image(buf, x=5, y=5, w=280)
    return bytes(pdf.output())


SCAN_ROWS = [
    ["HDFC BANK LIMITED"], ["Statement of account"], ["Account No : 50100123454821"],
    ["Statement From : 01/06/2026 To : 30/06/2026"],
    ["Date", "Narration", "Withdrawal Amt.", "Deposit Amt.", "Closing Balance"],
    ["01/06/26", "NEFT CR-ACME TECHNOLOGIES SALARY", "", "1,20,000.00", "2,05,000.00"],
    ["02/06/26", "UPI-SWIGGY-PAYMENT", "450.00", "", "2,04,550.00"],
    ["30/06/26", "CREDIT INTEREST CAPITALISED", "", "261.00", "2,04,811.00"],
]


def test_scanned_pdf_is_flagged_as_scan():
    doc = pdf_pages(_scan_pdf(SCAN_ROWS))
    assert doc.scanned == [0]


@pytest.mark.skipif(not ocr.rapidocr_available(), reason="rapidocr not installed (extra: ocr)")
def test_scanned_pdf_read_by_local_ocr_in_the_sandbox(store, settings):
    res = ingest_pdf(store, "scan.pdf", _scan_pdf(SCAN_ROWS), Profile(), LocalSubprocessSandbox(), settings)
    assert res.status == "added", res.error
    assert res.transactions == 3 and res.format_id == "hdfc_savings"
    assert any("on-device OCR" in w for w in res.warnings)


def test_scanned_pdf_via_local_vision_model_on_host(store, settings, monkeypatch):
    """OCR_MODE=ollama: the sandbox returns page images, the host asks the LOCAL model, the text is
    parsed in the sandbox again. The model is faked here."""
    text = "\n".join(" ".join(c for c in row if c) for row in SCAN_ROWS)
    seen = {}

    def fake_page(png, url, model, timeout_s=180.0):
        seen["url"] = url
        assert png.startswith(b"\x89PNG")
        return text

    monkeypatch.setattr(ocr, "ollama_reachable", lambda url, model: True)
    monkeypatch.setattr(ocr, "ollama_page", fake_page)
    s = settings.model_copy(update={"ocr_mode": "ollama"})
    res = ingest_pdf(store, "scan.pdf", _scan_pdf(SCAN_ROWS), Profile(), InProcessSandbox(ocr_mode="ollama"), s)
    assert res.status == "added", res.error
    assert res.transactions == 3 and seen["url"].startswith("http://127.0.0.1")
    assert any("on-device OCR" in w for w in res.warnings)


def test_scanned_pdf_without_any_ocr_fails_clearly(store, settings, monkeypatch):
    monkeypatch.setattr(ocr, "ollama_reachable", lambda url, model: False)
    s = settings.model_copy(update={"ocr_mode": "ollama"})
    res = ingest_pdf(store, "scan.pdf", _scan_pdf(SCAN_ROWS), Profile(), InProcessSandbox(ocr_mode="ollama"), s)
    assert res.status == "error" and "scan" in res.error


def test_reconcile_still_catches_ocr_misreads():
    text = "\n".join(" ".join(c for c in row if c) for row in SCAN_ROWS).replace("450.00", "430.00")
    st = parse_text(text, "f")
    reconcile(st)
    assert any("direction guessed" in w or "reconcile" in w for w in st.warnings) or st.reconciled is not True


def test_redaction_keeps_merchants_and_purpose_but_hides_people():
    from fincore.redact import Redactor
    r = Redactor()
    hdfc_upi = r.redact("UPI-SWIGGY-SWIGGY@ICICI-ICIC0DC0099-615234567890-PAYMENT FROM PHONE")
    assert "SWIGGY@ICICI" in hdfc_upi and "615234567890" not in hdfc_upi
    person_upi = r.redact("UPI-RAHUL K-rahul.k@okicici-ICIC0DC0099-615234567890-DINNER")
    assert "rahul.k@okicici" not in person_upi
    sepa = r.redact("SEPA-Max Mustermann-Miete Juni")
    assert "Mustermann" not in sepa and sepa.endswith("Miete Juni")


def test_profile_names_as_plain_string(tmp_path):
    from fincore.profile import load_profile
    f = tmp_path / "p.toml"
    f.write_text('[profile]\nnames = "Asha Verma"\ndob = "1990-01-31"\n', encoding="utf-8")
    p = load_profile(f)
    assert p.names == ["Asha Verma"] and "asha3101" in candidate_passwords(p)
