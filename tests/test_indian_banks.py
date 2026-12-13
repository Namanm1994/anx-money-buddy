"""ICICI / HDFC parsers against text shaped like pdfplumber output of the banks' standard layouts.

Fixtures are synthetic (made-up names and numbers). Replace or extend them with
redacted real samples when available.
"""
from datetime import date
from decimal import Decimal

from fincore.models import AccountKind, Direction
from fincore.parsers import detect, parse_text
from fincore.pipeline import reconcile

HDFC_SAV = """HDFC BANK LIMITED
MR TEST USER Account Branch : KORAMANGALA
Statement of account
Account No :50100123454821 OTHER
Statement From : 01/06/2026 To : 30/06/2026
Date Narration Chq./Ref.No. Value Dt Withdrawal Amt. Deposit Amt. Closing Balance
01/06/26 NEFT CR-HDFC0000001-ACME TECHNOLOGIES PVT N152261234567890 01/06/26 1,20,000.00 2,05,000.00
LTD-SALARY JUNE
02/06/26 UPI-SWIGGY-SWIGGY@ICICI-ICIC0DC0099- 0000615234567890 02/06/26 450.00 2,04,550.00
615234567890-PAYMENT FROM PHONE
05/06/26 ACH D- TP ACH ICICIPRULIFE-12345678 0000001234567 05/06/26 2,500.00 2,02,050.00
Page No .: 1
Date Narration Chq./Ref.No. Value Dt Withdrawal Amt. Deposit Amt. Closing Balance
10/06/26 CC 000485498XXXXXX1234 AUTOPAY SI-TAD 0000000000000000 10/06/26 14,311.00 1,87,739.00
30/06/26 CREDIT INTEREST CAPITALISED 0000000000000000 30/06/26 261.00 1,88,000.00
STATEMENT SUMMARY :-
Opening Balance Dr Count Cr Count Debits Credits Closing Bal
85,000.00 3 2 17,261.00 1,20,261.00 1,88,000.00
*Closing balance includes funds earmarked for hold and uncleared funds
"""

ICICI_SAV = """ICICI Bank Limited
Statement of Transactions in Savings Account Number: XXXXXXXX7731 for the period June 01, 2026 - June 30, 2026
DATE MODE** PARTICULARS DEPOSITS WITHDRAWALS BALANCE
01-06-2026 B/F 50,000.00
01-06-2026 UPI/615211112222/ZOMATO/zomato@hdfcbank/Pay 649.00 49,351.00
03-06-2026 NEFT-SBIN0001234-SALARY ACME 95,000.00 1,44,351.00
15-06-2026 ATM/CASH WDL/BLR 5,000.00 1,39,351.00
20-06-2026 UPI/615299998888/NETFLIX/netflix@icici 649.00 1,38,702.00
/Monthly
TOTAL 95,000.00 6,298.00
"""

HDFC_CARD = """HDFC Bank Credit Cards
Paytm HDFC Bank Credit Card Statement
Card No: 4893 77XX XXXX 9012 Statement Date:12/06/2026
Payment Due Date Total Dues Minimum Amount Due
02/07/2026 14,311.00 715.55
Credit Limit Available Credit Limit Available Cash Limit
2,00,000.00 1,85,689.00 80,000.00
Opening Balance Payment/ Credits Purchase/ Debits Finance Charges Total Dues
10,000.00 10,000.00 14,311.00 0.00 14,311.00
Domestic Transactions
Date Transaction Description Amount (in Rs.)
14/05/2026 SWIGGY BANGALORE 450.00
18/05/2026 NETBANKING TRANSFER (Ref# 00000012345678) 10,000.00 Cr
22/05/2026 AMAZON PAY INDIA BANGALORE 12,862.00
01/06/2026 FUEL SURCHARGE WAIVER EXCL TAX 999.00
05/06/2026 LATE FEE 0.00
"""

ICICI_CARD = """ICICI Bank Credit Card Statement
Amazon Pay ICICI Bank Credit Card 4315XXXXXXXX2208
STATEMENT SUMMARY
Statement Date : June 15, 2026
Payment Due Date : 03/07/2026
Total Amount due : 7,850.00
Minimum Amount due : 400.00
Credit Limit (Including cash) : 1,50,000.00
Previous Balance : 2,000.00
Date SerNo. Transaction Details Reward Points Intl.# amount Amount (in`)
16/05/2026 9876543210 BOOKMYSHOW MUMBAI IN 12 1,200.00
20/05/2026 9876543211 BBPS Payment received 0 2,000.00 CR
02/06/2026 9876543212 UBER INDIA SYSTEMS BANGALORE IN 6 650.00
10/06/2026 9876543213 APPLE.COM/BILL CORK IE 30 USD 72.00 6,000.00
"""


def test_detection_routes_each_layout():
    assert detect(HDFC_SAV).format_id == "hdfc_savings"
    assert detect(ICICI_SAV).format_id == "icici_savings"
    assert detect(HDFC_CARD).format_id == "hdfc_card"
    assert detect(ICICI_CARD).format_id == "icici_card"


def test_hdfc_savings_balance_drives_direction_and_reconciles():
    st = parse_text(HDFC_SAV, "f1")
    assert st.account_id == "SAV_4821" and st.institution == "HDFC Bank"
    assert (st.period_start, st.period_end) == (date(2026, 6, 1), date(2026, 6, 30))
    assert st.opening_balance == Decimal("85000.00") and st.closing_balance == Decimal("188000.00")
    assert len(st.transactions) == 5
    sal = st.transactions[0]
    assert sal.direction == Direction.CREDIT and sal.amount == Decimal("120000.00")
    assert "SALARY JUNE" in sal.description  # wrapped narration joined
    swiggy = st.transactions[1]
    assert swiggy.direction == Direction.DEBIT and "SWIGGY" in swiggy.description
    assert "Page No" not in " ".join(t.description for t in st.transactions)
    reconcile(st)
    assert st.reconciled is True, st.warnings


def test_icici_savings_bf_row_is_opening_not_a_transaction():
    st = parse_text(ICICI_SAV, "f2")
    assert st.account_id == "SAV_7731" and st.opening_balance == Decimal("50000.00")
    assert len(st.transactions) == 4
    assert [t.direction for t in st.transactions] == [Direction.DEBIT, Direction.CREDIT, Direction.DEBIT, Direction.DEBIT]
    assert st.transactions[3].description.endswith("/Monthly")
    assert (st.period_start, st.period_end) == (date(2026, 6, 1), date(2026, 6, 30))
    reconcile(st)
    assert st.reconciled is True, st.warnings


def test_hdfc_card_summary_fields_and_credits():
    st = parse_text(HDFC_CARD, "f3")
    assert st.account_kind == AccountKind.CARD and st.account_id == "CARD_9012"
    assert st.due_date == date(2026, 7, 2)
    assert st.closing_balance == Decimal("14311.00") and st.min_due == Decimal("715.55")
    assert st.credit_limit == Decimal("200000.00") and st.opening_balance == Decimal("10000.00")
    assert len(st.transactions) == 4  # zero-amount row dropped
    pay = st.transactions[1]
    assert pay.direction == Direction.CREDIT and pay.amount == Decimal("10000.00")
    assert pay.description.startswith("NETBANKING TRANSFER")
    reconcile(st)
    assert st.reconciled is True, st.warnings


def test_icici_card_inline_summary_and_foreign_amount():
    st = parse_text(ICICI_CARD, "f4")
    assert st.account_id == "CARD_2208" and st.institution == "ICICI Bank"
    assert st.due_date == date(2026, 7, 3) and st.min_due == Decimal("400.00")
    assert st.closing_balance == Decimal("7850.00") and st.credit_limit == Decimal("150000.00")
    amounts = [(t.amount, t.direction) for t in st.transactions]
    assert amounts == [(Decimal("1200.00"), Direction.DEBIT), (Decimal("2000.00"), Direction.CREDIT),
                       (Decimal("650.00"), Direction.DEBIT), (Decimal("6000.00"), Direction.DEBIT)]
    assert "BOOKMYSHOW" in st.transactions[0].description
    reconcile(st)
    assert st.reconciled is True, st.warnings


def test_savings_row_with_wrong_balance_is_flagged():
    bad = HDFC_SAV.replace("450.00 2,04,550.00", "450.00 2,04,000.00")
    st = parse_text(bad, "f5")
    assert any("direction guessed" in w for w in st.warnings)


def test_hdfc_fixed_width_wrap_is_rejoined_without_spaces():
    st = parse_text(HDFC_SAV, "f6")
    assert st.transactions[1].description == "UPI-SWIGGY-SWIGGY@ICICI-ICIC0DC0099-615234567890-PAYMENT FROM PHONE"
