"""ICICI's real statement layout (synthetic values): the remarks cell is centred on the dated row, so the
payee name and "UPI/..." print ABOVE the date line and the bank ref BELOW it; pages end in "Total:"
subtotal rows; a second account's table follows in the same file."""
import pytest

from fincore.extract import pdf_pages
from fincore.parsers import parse_text
from fincore.parsers.indian_banks import icici_upi
from fincore.profile import Profile
from fincore.redact import Redactor

fpdf = pytest.importorskip("fpdf")

X = {"date": 12, "mode": 32, "part": 62, "dep": 128, "wd": 150, "bal": 178}


def _icici_pdf() -> bytes:
    pdf = fpdf.FPDF()
    pdf.set_font("Helvetica", size=7)

    def page(acct: str, rows: list[tuple], subtotal: str, bf: str | None = None):
        pdf.add_page()
        pdf.text(12, 12, "ICICI Bank Limited")
        pdf.text(12, 20, f"Statement of Transactions in Savings Account {acct} in INR for the period September 01, 2026 - September 30, 2026")
        for k, label in (("date", "DATE"), ("mode", "MODE"), ("part", "PARTICULARS"), ("dep", "DEPOSITS"),
                         ("wd", "WITHDRAWALS"), ("bal", "BALANCE")):
            pdf.text(X[k], 28, label)
        y = 36
        if bf:
            pdf.text(X["date"], y, "01-09-2026"); pdf.text(X["part"], y, "B/F"); pdf.text(X["bal"], y, bf)
            y += 10
        for date, above, below, dep, wd, bal in rows:
            for i, t in enumerate(above):
                pdf.text(X["part"], y - 3 * (len(above) - i), t)
            pdf.text(X["date"], y, date)
            if dep: pdf.text(X["dep"], y, dep)
            if wd: pdf.text(X["wd"], y, wd)
            pdf.text(X["bal"], y, bal)
            for i, t in enumerate(below):
                pdf.text(X["part"], y + 3 * (i + 1), t)
            y += 14
        pdf.text(X["date"], y, subtotal)

    page("XXXXXXXX7075", [
        ("01-09-2026", ["ASHA VERMA", "UPI/ASHA VERM/asha.v@/Sent using/YES"], ["BANKL/214626291729/PTMC162DE844", "7B3BDC"],
         "", "216.00", "10,784.00"),
        ("03-09-2026", ["Mother Dairy Booth No 870", "UPI/Mother Dair/paytmqr2810050501@paytm/Groceries/YES"],
         ["P/625531237722/PTM0E21625EE6", "F2"], "", "40.00", "10,744.00"),
    ], "Total: 0.00 256.00 10,744.00", bf="11,000.00")
    page("XXXXXXXX7075", [
        ("24-09-2026", ["RAHUL SHARMA", "UPI/RAHUL SHAR/9876543210@ybl/Self Trans/AU SMALL"],
         ["A/215403611315/PTM1F984AF65", "7F2DF"], "5,000.00", "", "15,744.00"),
    ], "Total: 5,000.00 0.00 15,744.00")
    page("XXXXXXXX9912", [
        ("30-09-2026", [], [], "9.00", "", "1,009.00"),
    ], "Total: 9.00 0.00 1,009.00", bf="1,000.00")
    return bytes(pdf.output())


def test_centred_remarks_stay_with_their_row_across_pages_and_accounts():
    st = parse_text(pdf_pages(_icici_pdf()).text, "f1")
    assert st.format_id == "icici_savings" and st.account_id == "SAV_7075"
    assert [(t.date.day, str(t.amount)) for t in st.transactions] == [(1, "216.00"), (3, "40.00"), (24, "5000.00")]
    d1, d3, d24 = (t.description for t in st.transactions)
    assert d1.startswith("UPI/214626291729/ASHA VERMA/asha.v@") and "Mother" not in d1
    assert d3.startswith("UPI/625531237722/Mother Dairy Booth No 870/") and "RAHUL" not in d3
    assert d24.startswith("UPI/215403611315/RAHUL SHARMA/9876543210@ybl")
    assert any("ending 9912" in w for w in st.warnings)


def test_icici_rows_mask_people_and_keep_shops():
    st = parse_text(pdf_pages(_icici_pdf()).text, "f1")
    r = Redactor()
    out = [r.redact(t.description) for t in st.transactions]
    assert "ASHA" not in out[0] and "asha.v@" not in out[0] and "[PERSON_" in out[0]
    assert "Mother Dairy Booth No 870" in out[1]
    assert "RAHUL" not in out[2] and "9876543210" not in out[2]


@pytest.mark.parametrize("raw,want", [
    ("PRIYA K UPI/PRIYA K/priya@okaxis/Dinner/HDFC A/612345678901/PTMAB12", "UPI/612345678901/PRIYA K/priya@okaxis/Dinner/HDFC"),
    ("UPI/ZOMATO/zomato@hdfcbank/Pay", "UPI//ZOMATO/zomato@hdfcbank/Pay"),
    ("NEFT-SBIN0001234-SALARY", "NEFT-SBIN0001234-SALARY"),
])
def test_icici_upi_canonical_form(raw, want):
    assert icici_upi(raw) == want


def test_titled_family_payee_and_neft_utr_masked():
    r = Redactor(own_names=["Test Verma"])
    assert "Deeksha" not in r.redact("UPI/612345678901/Mrs Deeksha Verma/dv@okicici/Sent")
    out = r.redact("Test Verma NEFT-IDIBH27260179305-Test Verma-ATTN FUND")
    assert "27260179305" not in out and "Verma" not in out
