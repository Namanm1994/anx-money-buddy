from datetime import date
from decimal import Decimal

import pytest

from fincore.models import AccountKind, Direction
from fincore.parsers import ParseError, UnsupportedFormat, parse_text
from fincore.pipeline import reconcile
from fincore.sample_data import generate

SAV = """SYNTHETIC STATEMENT v1
INSTITUTION: Demo Bank
ACCOUNT TYPE: SAVINGS
ACCOUNT: XXXXXXXX4821
PERIOD: 2026-06-01 TO 2026-06-30
OPENING BALANCE: 1,000.00
CLOSING BALANCE: 1,400.00
TXN | DATE | DESCRIPTION | DEBIT | CREDIT
TXN | 2026-06-01 | NEFT SALARY | | 500.00
TXN | 2026-06-02 | SWIGGY | 100.00 |
"""


def test_synthetic_parse():
    st = parse_text(SAV, "f1")
    assert st.account_id == "SAV_4821" and st.account_kind == AccountKind.SAVINGS
    assert st.period_start == date(2026, 6, 1) and len(st.transactions) == 2
    assert st.transactions[0].direction == Direction.CREDIT and st.transactions[0].amount == Decimal("500.00")
    assert all(t.id for t in st.transactions)
    reconcile(st)
    assert st.reconciled is True


def test_reconcile_gap_is_flagged_not_dropped():
    st = parse_text(SAV.replace("CLOSING BALANCE: 1,400.00", "CLOSING BALANCE: 1,450.00"), "f1")
    reconcile(st)
    assert st.reconciled is False and st.reconcile_gap == Decimal("-50.00")
    assert st.warnings


def test_card_reconcile_uses_card_formula():
    # card: previous due + charges - payments = new due (F4)
    for name, text in generate():
        st = parse_text(text, name)
        reconcile(st)
        assert st.reconciled, name


def test_csv_parser():
    text = "# account_type: card\n# account: XXXX9012\ndate,description,debit,credit\n05/06/2026,NETFLIX,649.00,\n06/06/2026,PAYMENT RECEIVED,,649.00\n"
    st = parse_text(text, "f2")
    assert st.account_id == "CARD_9012" and len(st.transactions) == 2
    assert st.reconciled is None


def test_unknown_format_rejected():
    with pytest.raises(UnsupportedFormat):
        parse_text("Some random bank PDF text", "f3")


def test_row_with_both_columns_rejected():
    with pytest.raises(ParseError):
        parse_text(SAV.replace("| 100.00 |", "| 100.00 | 5.00"), "f4")
