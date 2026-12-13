"""PII masking that works with NO profile: holder name from the statement header, phone numbers in any
country format, numbers after an A/c label (also masked ones), masked card numbers, title + block-letter
names, and names after transfer words. Synthetic values only."""
import pytest

from fincore.guard import OutboundGuard
from fincore.parsers.holder import holder_names
from fincore.pipeline import ingest_text
from fincore.profile import Profile
from fincore.redact import Redactor
from fincore.store import Store
from test_indian_banks import HDFC_SAV

ICICI_HEAD = "ICICI Bank Limited\nDetailed Statement\nAccount Number : XXXXXXXX7731 - INR - Test User\n"


@pytest.mark.parametrize("text,name", [
    ("HDFC BANK LIMITED\nMR TEST USER Account Branch : KORAMANGALA\n", "TEST USER"),
    (ICICI_HEAD, "Test User"),
    ("Customer Name : Asha Verma\n", "Asha Verma"),
    ("Kontoinhaber: Max Mustermann\n", "Max Mustermann"),
    ("Card Holder Name: MS PRIYA K SHAH\n", "PRIYA K SHAH"),
])
def test_holder_name_from_header(text, name):
    assert holder_names(text) == [name]


def test_holder_names_ignore_body_and_bank_words():
    assert holder_names("Statement of account\nDate Narration Withdrawal\n") == []


@pytest.mark.parametrize("raw,gone", [
    ("Call +49 151 23456789 now", "23456789"),
    ("Mobile +91 98765 43210", "43210"),
    ("ph 98765 43210", "43210"),
    ("A/c No: XXXXXXXX7731 credited", "7731"),
    ("Account Number 50100123454821", "50100123454821"),
    ("CC 4315XXXXXXXX2208 AUTOPAY", "2208"),
    ("PAID TO MR RAHUL SHARMA", "RAHUL"),
    ("TRANSFER TO Rahul Sharma", "Rahul"),
])
def test_patterns_mask_without_profile(raw, gone):
    out = Redactor().redact(raw)
    assert gone not in out, out


def test_transfer_to_a_shop_keeps_the_shop():
    assert "Netflix" in Redactor().redact("TRANSFER TO Netflix Entertainment Services")


def test_self_transfer_name_masked_with_no_profile_and_guard_learns_it():
    text = HDFC_SAV.replace("30/06/26 CREDIT INTEREST CAPITALISED",
                            "30/06/26 IMPS-612345678901-TEST USER-SELF TRANSFER")
    store = Store()
    res = ingest_text(store, text, "f1", Profile())
    assert res.status == "added", res.error
    descs = " ".join(t.description for t in store.transactions())
    assert "TEST USER" not in descs.upper() and "[NAME_" in descs
    learned = [k.split(":", 1)[1] for k in store.token_map.tokens if k.startswith("NAME:")]
    assert OutboundGuard(learned).scan_text("money for test user") == "NAME"


def test_merchant_label_dropped_when_payee_is_masked():
    from fincore.models import AccountKind, Direction, Statement, Transaction
    from datetime import date
    from decimal import Decimal
    from fincore.pipeline import ingest_statement
    t = Transaction(account_id="SAV_1", account_kind=AccountKind.SAVINGS, date=date(2026, 9, 14),
                    description="UPI/612345678901/Mrs Asha Verma/q123456@ybl/Sent", amount=Decimal("500"),
                    direction=Direction.DEBIT, balance=Decimal("500"), file_id="f1")
    st = Statement(file_id="f1", account_id="SAV_1", account_kind=AccountKind.SAVINGS, institution="X",
                   period_start=date(2026, 9, 1), period_end=date(2026, 9, 30), opening_balance=Decimal("1000"),
                   closing_balance=Decimal("500"), transactions=[t])
    store = Store()
    ingest_statement(store, st, Profile(names=["Test Verma"]))
    (row,) = store.transactions()
    assert "Verma" not in (row.merchant or "") and "Verma" not in row.description
