"""Investment platforms (Upstox & co.) and the user's own category rules from profile.local.toml."""
from datetime import date
from decimal import Decimal

import pytest

from fincore.categorize import categorize_all, investment_platform
from fincore.models import AccountKind, Direction, Transaction, TxnKind
from fincore.pipeline import ingest_text
from fincore.profile import Profile, load_profile
from fincore.redact import Redactor


def _t(desc, credit=False, rules=None):
    t = Transaction("SAV_1", AccountKind.SAVINGS, date(2026, 6, 1), desc, Decimal("100"),
                    Direction.CREDIT if credit else Direction.DEBIT, "f")
    categorize_all([t], rules)
    return t


@pytest.mark.parametrize("desc,label", [
    ("UPI/412345678901/UPSTOX/upstox@icici/Payment", "Upstox"),
    ("UPI/412345678901/Upstox Securities/upstoxsec@hdfcbank/", "Upstox"),
    ("NEFT-N1234-RKSV SECURITIES INDIA PVT LTD-", "Upstox"),
    ("UPI/412345678901/Indian Clearing Corporation/iccl@ybl/", "Indian Clearing Corporation"),
    ("ACH/ZERODHA BROKING/123", "Zerodha"),
    ("BIL/ONL/ANGEL ONE LTD", "Angel One"),
    ("NACH/CAMS SIP 12345", "CAMS (mutual funds)"),
    ("TRF TO PPF A/C 12345", "PPF"),
])
def test_platform_payments_are_investments_and_keep_their_names(desc, label):
    t = _t(desc)
    assert (t.kind, t.category, t.merchant) == (TxnKind.INVESTMENT, "Investments", label)
    assert "[PERSON" not in Redactor().redact(desc)


def test_money_back_from_a_platform_is_not_income():
    t = _t("NEFT-UPSTOX SECURITIES-WITHDRAWAL", credit=True)
    assert t.kind == TxnKind.SELF_TRANSFER and t.category == "Investments"
    assert _t("ACH/ZERODHA DIVIDEND", credit=True).kind == TxnKind.INCOME  # dividends stay income


@pytest.mark.parametrize("text", ["DHANRAJ SINGH", "CAMSHAFT MOTORS", "PPFAS TOWERS", "SAMCOM"])
def test_lookalike_words_do_not_match(text):
    assert investment_platform(text) is None


RULES = {"Rent": ["Ramesh Kumar"], "Investments": ["my broker"], "Income": ["ACME"], "Groceries": ["ACME"]}


def test_user_rules_win_and_names_stay_hidden():
    rent = _t("UPI/41/RAMESH KUMAR/ramesh@okaxis/", rules=RULES)
    assert (rent.kind, rent.category, rent.category_source) == (TxnKind.SPEND, "Rent", "user")
    assert "RAMESH" not in Redactor().redact(rent.description)
    inv = _t("IMPS-41-MY BROKER-", rules=RULES)
    assert inv.kind == TxnKind.INVESTMENT and inv.category == "Investments"


def test_credit_rules_only_take_income_investments_or_transfers():
    assert _t("NEFT-ACME TECH-", credit=True, rules={"Income": ["ACME"]}).kind == TxnKind.INCOME
    t = _t("NEFT-ACME TECH-", credit=True, rules={"Groceries": ["ACME"]})
    assert t.category != "Groceries"


def test_user_rule_needs_whole_words():
    assert _t("UPI/41/ACMEX STORE/a@ybl/", rules={"Rent": ["ACME"]}).category != "Rent"


def test_profile_reads_rules_and_reports_bad_category(tmp_path):
    f = tmp_path / "p.toml"
    f.write_text('[profile]\nnames = ["A B"]\n[categories]\n"investments" = ["UPSTOX X"]\n'
                 '"Rent" = "LANDLORD"\n"Bribes" = ["X"]\n', encoding="utf-8")
    p = load_profile(f)
    assert p.category_rules == {"Investments": ["UPSTOX X"], "Rent": ["LANDLORD"]}
    assert len(p.rule_warnings) == 1 and "Bribes" in p.rule_warnings[0]


def test_rules_reach_ingest_and_warnings_show(store):
    text = "\n".join([
        "SYNTHETIC STATEMENT v1", "INSTITUTION: Demo Bank", "ACCOUNT TYPE: SAVINGS", "ACCOUNT: XXXXXXXX1111",
        "PERIOD: 2026-06-01 TO 2026-06-30", "OPENING BALANCE: 1,000.00", "CLOSING BALANCE: 900.00",
        "TXN | 2026-06-05 | UPI/123456789012/LANDLORD JI/ll@okaxis/june | 100.00 |",
    ])
    profile = Profile(category_rules={"Rent": ["LANDLORD JI"]}, rule_warnings=["Your rule for \"X\" was skipped"])
    res = ingest_text(store, text, "fx1", profile)
    assert res.status == "added" and any("skipped" in w for w in res.warnings)
    assert store.transactions()[0].category == "Rent"
