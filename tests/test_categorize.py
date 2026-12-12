from datetime import date
from decimal import Decimal

from fincore.categorize import categorize_all, classify, missing_card_warnings
from fincore.models import AccountKind, Direction, Transaction, TxnKind


def tx(desc, amount="100", direction=Direction.DEBIT, kind=AccountKind.SAVINGS, day=1, acct=None):
    t = Transaction(account_id=acct or ("SAV_1" if kind == AccountKind.SAVINGS else "CARD_9012"), account_kind=kind,
                    date=date(2026, 6, day), description=desc, amount=Decimal(amount), direction=direction, file_id="f")
    t.assign_id(day * 1000 + len(desc))
    return t


def test_card_bill_is_liability_not_spend():
    t = classify(tx("CC PAYMENT XXXXXXXXXXXX9012 CARD BILL PAYMENT"))
    assert t.kind == TxnKind.LIABILITY_PAYMENT


def test_card_side_payment_is_repayment():
    t = classify(tx("PAYMENT RECEIVED - THANK YOU", direction=Direction.CREDIT, kind=AccountKind.CARD))
    assert t.kind == TxnKind.CARD_REPAYMENT


def test_self_transfer():
    assert classify(tx("IMPS SELF TRANSFER TO OWN ACCOUNT")).kind == TxnKind.SELF_TRANSFER


def test_cashback_is_income():
    assert classify(tx("CASHBACK CREDIT", direction=Direction.CREDIT, kind=AccountKind.CARD)).kind == TxnKind.INCOME


def test_gst_on_fee_is_fee_and_aws_is_not_shopping():
    assert classify(tx("IGST ON LATE PAYMENT FEE", kind=AccountKind.CARD)).category == "Fees & Charges"
    assert classify(tx("AMAZON WEB SERVICES", kind=AccountKind.CARD)).merchant == "AWS"
    assert classify(tx("AMAZON PAY INDIA", kind=AccountKind.CARD)).category == "Shopping"


def test_word_boundaries():
    assert classify(tx("COCA COLA STORE", kind=AccountKind.CARD)).merchant is None  # not "Ola"


def test_person_upi_and_rent_note():
    assert classify(tx("UPI/612300000001/PRIYA SHAH/priya@oksbi/Dinner")).category == "Transfer to person"
    assert classify(tx("UPI/612300000002/RAVI K/ravi@okaxis/RENT")).category == "Rent"
    assert classify(tx("UPI/612300000003/SPOTIFY/spotify@ybl/Payment")).merchant == "Spotify"


def test_matched_refund_nets_unmatched_becomes_credit():
    buy = tx("AMAZON PAY INDIA", "1500", kind=AccountKind.CARD, day=3)
    refund = tx("REFUND AMAZON PAY INDIA", "500", Direction.CREDIT, AccountKind.CARD, day=9)
    stray = tx("REFUND FLIPKART", "300", Direction.CREDIT, AccountKind.CARD, day=10)
    categorize_all([buy, refund, stray])
    assert refund.kind == TxnKind.REFUND and refund.category == "Shopping"
    assert stray.kind == TxnKind.OTHER_CREDIT


def test_reversal_pairs_and_drops_both():
    buy = tx("UPI/612300000009/ZEPTO/zepto@ybl/Payment", "845", day=2)
    rev = tx("REVERSAL UPI ZEPTO", "845", Direction.CREDIT, day=3)
    categorize_all([buy, rev])
    assert buy.kind == TxnKind.REVERSAL and rev.kind == TxnKind.REVERSAL


def test_missing_card_warning():
    pays = [classify(tx("CC PAYMENT XXXX7788 CARD BILL PAYMENT")), classify(tx("CC PAYMENT XXXX9012 CARD BILL PAYMENT"))]
    warnings = missing_card_warnings(pays, {"CARD_9012"})
    assert len(warnings) == 1 and "CARD_7788" in warnings[0]
