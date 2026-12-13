"""7 more Indian banks (savings + card) and 6 more European exports. Synthetic samples built from the
banks' published layouts: every one must parse, reconcile, and be told apart by its letterhead."""
from datetime import date
from decimal import Decimal

import pytest

from fincore.parsers import detect, parse_text
from fincore.parsers.european_banks import supported_banks
from fincore.parsers.indian_banks import letterhead_bank


def _indian(bank_line: str, date_fmt: list[str], header: str) -> str:
    d1, d2, d3 = date_fmt
    return f"""{bank_line}
Account Statement  IFSC: XXXX0001234  Account No: XXXXXXX4321
Statement from {d1} to {d3}
{header}
{d1} Opening Balance 10,000.00
{d1} UPI/612345678901/SWIGGY/swiggy@icici/Food 450.00 9,550.00
{d2} NEFT-SBIN0001234-ACME TECHNOLOGIES-SALARY 50,000.00 59,550.00
{d3} UPI/612345678902/HDFC BANK LOAN EMI 5,000.00 54,550.00
"""


INDIAN = [
    ("sbi_savings", "STATE BANK OF INDIA", ["01 Jun 2026", "05 Jun 2026", "28 Jun 2026"],
     "Txn Date Value Date Description Ref No./Cheque No. Debit Credit Balance"),
    ("axis_savings", "AXIS BANK LIMITED", ["01-06-2026", "05-06-2026", "28-06-2026"],
     "Tran Date Chq No Particulars Debit Credit Balance"),
    ("kotak_savings", "Kotak Mahindra Bank Ltd", ["01-06-2026", "05-06-2026", "28-06-2026"],
     "Date Narration Chq/Ref No Withdrawal (Dr) Deposit (Cr) Balance"),
    ("idfc_savings", "IDFC FIRST Bank", ["01-Jun-2026", "05-Jun-2026", "28-Jun-2026"],
     "Transaction Date Value Date Particulars Cheque No Debit Credit Balance"),
    ("yes_savings", "YES BANK", ["01/06/2026", "05/06/2026", "28/06/2026"],
     "Transaction Date Value Date Description Withdrawals Deposits Running Balance"),
    ("bob_savings", "Bank of Baroda", ["01/06/2026", "05/06/2026", "28/06/2026"],
     "DATE PARTICULARS CHQ.NO. WITHDRAWALS DEPOSITS BALANCE"),
    ("pnb_savings", "Punjab National Bank", ["01/06/2026", "05/06/2026", "28/06/2026"],
     "Txn Date Description Cheque No Dr Amount Cr Amount Balance"),
]


@pytest.mark.parametrize("fmt,bank,dates,header", INDIAN)
def test_indian_bank_savings(fmt, bank, dates, header):
    text = _indian(bank, dates, header)
    assert detect(text).format_id == fmt
    st = parse_text(text, "f1")
    assert [str(t.amount) for t in st.transactions] == ["450.00", "50000.00", "5000.00"]
    assert [t.direction.value for t in st.transactions] == ["debit", "credit", "debit"]
    assert st.opening_balance == Decimal("10000.00") and st.closing_balance == Decimal("54550.00")
    assert st.period_start == date(2026, 6, 1) and any("not yet tested" in w for w in st.warnings)


def test_upi_notes_naming_other_banks_do_not_change_the_bank():
    text = _indian("AXIS BANK LIMITED", ["01-06-2026", "05-06-2026", "28-06-2026"],
                   "Tran Date Particulars Debit Credit Balance")
    assert "HDFC BANK" in text and letterhead_bank(text) == "axis"


def test_unknown_indian_bank_uses_generic_reader():
    text = _indian("Some Cooperative Bank", ["01/06/2026", "05/06/2026", "28/06/2026"],
                   "Date Particulars Withdrawals Deposits Balance").replace("HDFC BANK LOAN", "LOAN")
    st = parse_text(text, "f1")
    assert st.institution == "Bank (India)" and len(st.transactions) == 3


def test_other_bank_credit_card():
    text = """SBI Card
SimplySAVE SBI Card Credit Card Statement  Card No: XXXX XXXX XXXX 1234
Statement Date 12 Jun 2026  Payment Due Date 02 Jul 2026
Total Amount Due 1,450.00  Minimum Amount Due 100.00  Credit Limit 1,00,000.00
Date Transaction Details Amount
14 May 2026 SWIGGY BANGALORE 450.00
20 May 2026 AMAZON PAY INDIA 1,000.00
"""
    assert detect(text).format_id == "sbi_card"
    st = parse_text(text, "f1")
    assert [str(t.amount) for t in st.transactions] == ["450.00", "1000.00"]


EU = {
    "sparkasse_csv": ('"Auftragskonto";"Buchungstag";"Valutadatum";"Buchungstext";"Verwendungszweck";'
                      '"Beguenstigter/Zahlungspflichtiger";"Kontonummer/IBAN";"BIC (SWIFT-Code)";"Betrag";"Waehrung";"Info"\n'
                      '"DE00123";"02.06.26";"02.06.26";"LASTSCHRIFT";"Strom Juni";"Stadtwerke GmbH";"DE11";"X";"-80,00";"EUR";"Umsatz gebucht"\n'
                      '"DE00123";"30.06.26";"30.06.26";"GUTSCHRIFT";"Gehalt";"ACME GmbH";"DE22";"Y";"2.500,00";"EUR";"Umsatz gebucht"\n',
                      ["80.00", "2500.00"], "EUR"),
    "rabobank_csv": ('"IBAN/BBAN","Munt","BIC","Volgnr","Datum","Rentedatum","Bedrag","Saldo na trn","Tegenrekening IBAN/BBAN",'
                     '"Naam tegenpartij","Omschrijving-1"\n'
                     '"NL00RABO0123","EUR","RABONL2U","000000000000001","2026-06-02","2026-06-02","-12,50","987,50","NL11",'
                     '"Albert Heijn","Boodschappen"\n'
                     '"NL00RABO0123","EUR","RABONL2U","000000000000002","2026-06-30","2026-06-30","+500,00","1487,50","NL22",'
                     '"Werkgever BV","Salaris"\n', ["12.50", "500.00"], "EUR"),
    "societe_generale_csv": ("=\"0001234\";Compte courant;\n\nDate de l'opération;Libellé;Détail de l'écriture;"
                             "Montant de l'opération;Devise\n02/06/2026;CARTE X1234;CARTE X1234 CARREFOUR;-45,20;EUR\n"
                             "30/06/2026;VIR RECU;VIR RECU SALAIRE ACME;2000,00;EUR\n", ["45.20", "2000.00"], "EUR"),
    "barclays_uk_csv": ("Number,Date,Account,Amount,Subcategory,Memo\n,02/06/2026,20-00-00 12345678,-23.40,PAYMENT,TESCO STORES\n"
                        ",30/06/2026,20-00-00 12345678,1800.00,DIRECTDEP,ACME LTD SALARY\n", ["23.40", "1800.00"], "GBP"),
    "monzo_csv": ("Transaction ID,Date,Time,Type,Name,Emoji,Category,Amount,Currency,Local amount,Local currency,"
                  "Notes and #tags,Address,Receipt,Description,Category split,Money Out,Money In\n"
                  "tx_1,02/06/2026,12:00:00,Card payment,Pret A Manger,,Eating out,-4.50,GBP,-4.50,GBP,,,,PRET,,-4.50,\n"
                  "tx_2,30/06/2026,09:00:00,Faster payment,ACME LTD,,Income,1500.00,GBP,1500.00,GBP,,,,SALARY,,,1500.00\n",
                  ["4.50", "1500.00"], "GBP"),
}


@pytest.mark.parametrize("fmt", list(EU))
def test_more_european_exports(fmt):
    text, amounts, cur = EU[fmt]
    assert detect(text).format_id == fmt
    st = parse_text(text, "f1")
    assert [str(t.amount) for t in st.transactions] == amounts and st.currency == cur
    assert [t.direction.value for t in st.transactions] == ["debit", "credit"]
    assert any("not yet tested" in w for w in st.warnings)


def test_abn_amro_txt():
    text = ("123456789\tEUR\t20260602\t1000,00\t987,55\t20260602\t-12,45\t"
            "/TRTP/SEPA OVERBOEKING/IBAN/NL00BANK0123/BIC/BANKNL2A/NAME/J JANSEN/REMI/Lunch/EREF/NOTPROVIDED\n"
            "123456789\tEUR\t20260630\t987,55\t2987,55\t20260630\t2000,00\t"
            "/TRTP/SEPA OVERBOEKING/IBAN/NL11/BIC/X/NAME/ACME BV/REMI/Salaris juni/EREF/1\n")
    assert detect(text).format_id == "abn_amro_txt"
    st = parse_text(text, "f1")
    assert st.opening_balance == Decimal("1000.00") and st.closing_balance == Decimal("2987.55")
    assert st.transactions[0].description == "SEPA-J JANSEN-Lunch"


def test_supported_list_counts_and_flags():
    banks = {b["bank"]: b for b in supported_banks()}
    assert len([b for b in banks if b != "Any SEPA bank"]) == 13
    assert banks["Deutsche Bank"]["verified"] and not banks["Monzo"]["verified"]


AXIS_CARD = """Axis Bank Neo Credit Card
Test User
PAYMENT SUMMARY
Total Payment Due Minimum Payment Due Statement Period Payment Due Date Statement Generation Date
1,449.00 Dr 100.00 Dr 12/06/2026 - 10/07/2026 30/07/2026 10/07/2026
Credit Card Number Credit Limit Available Credit Limit Available Cash Limit
418688******0326 225,000.00 223,551.00 90,000.00
Account Summary
DATE TRANSACTION DETAILS MERCHANT CATEGORY AMOUNT (Rs.)
14/06/2026 ZOMATO,GURGAON RESTAURANTS 450.00 Dr
20/06/2026 BBPS PAYMENT RECEIVED - BD016168 1,000.00 Cr
08/07/2026 BLINKIT,GURGAON DEPT STORES 999.00 Dr
Your cheque should be payable to Axis Bank Card No.418688******0326. Please write your NAME on the reverse.
**** End of Statement ****
Interest on Rs. 25,000 @ 3.75% p.m. from 12th June to 11th July 117.99
"""

HDFC_CARD_2026 = """Tata Neu HDFC Bank Credit Card Statement
Credit Card No. 402377XXXXXX1128
Statement Date 01 Dec, 2026
Billing Period 02 Nov, 2026 - 01 Dec, 2026
PREVIOUS STATEMENT DUES PAYMENTS/CREDITS PURCHASES/DEBIT FINANCE CHARGES TOTAL AMOUNT DUE
_ C1,100.00
C1,000.00 C1,000.00 + C1,100.00 + C0.00 =
TOTAL CREDIT LIMIT
(Including Cash) AVAILABLE CREDIT LIMIT AVAILABLE CASH LIMIT MINIMUM DUE DUE DATE
C200.00 21 Dec, 2026
C3,17,000 C2,69,276 C1,26,800
Domestic Transactions
DATE & TIME TRANSACTION DESCRIPTION REWARDS AMOUNT PI
05/11/2026| 10:00 SWIGGY BANGALORE + 10 C 450.00 l
10/11/2026| 11:00 NETBANKING TRANSFER (Ref# 000000123456) + C 1,000.00 l
20/11/2026| 12:00 AMAZON PAY INDIA + 6 C 650.00 l
"""


def test_axis_card_summary_row_and_footer():
    st = parse_text(AXIS_CARD, "f1")
    assert st.institution == "Axis Bank" and st.account_kind.value == "card"
    assert [str(t.amount) for t in st.transactions] == ["450.00", "1000.00", "999.00"]
    assert st.closing_balance == Decimal("1449.00") and st.min_due == Decimal("100.00")
    assert st.due_date == date(2026, 7, 30) and (st.period_start, st.period_end) == (date(2026, 6, 12), date(2026, 7, 10))
    assert st.transactions[-1].description == "BLINKIT,GURGAON DEPT STORES"


def test_hdfc_card_2026_layout():
    st = parse_text(HDFC_CARD_2026, "f1")
    assert st.format_id == "hdfc_card"
    assert [(str(t.amount), t.direction.value) for t in st.transactions] == [
        ("450.00", "debit"), ("1000.00", "credit"), ("650.00", "debit")]
    assert st.opening_balance == Decimal("1000.00") and st.closing_balance == Decimal("1100.00")
    assert st.min_due == Decimal("200.00") and st.due_date == date(2026, 12, 21)
    assert st.credit_limit == Decimal("317000")


ICICI_CARD_2026 = """CREDIT CARD STATEMENT
Test User
STATEMENT DATE
February 15, 2026
PAYMENT DUE DATE
March 5, 2026
STATEMENT SUMMARY
Total Amount due
`1,000.00 CR = + + -
Minimum Amount due CREDIT SUMMARY
`0.00
Credit Limit (Including cash) Available Credit (Including cash) Cash Limit Available Cash
total amount due on the card `45,000.00 `45,000.00 `9,000.00 `9,000.00
SPENDS OVERVIEW Date SerNo. Transaction Details Reward Points Intl.# Amount (in`)
4000XXXXXXXX1234
10% 20/01/2026 12345678901 SWIGGY BANGALORE IN 5 500.00
Dining-15% 25/01/2026 12345678902 AMAZON PAY IN 2 300.00
2% cashback on 28/01/2026 12345678903 FUEL SURCHARGE 0 9.00
Total Points earned* 7
ICICI Bank Credit Card GST Number: 00AAAAA0000A0AA
Statement period : January 16, 2026 to February 15, 2026
Previous Balance Purchases / Charges Cash Advances Payments / Credits
`200.00 `809.00 `0.00 `2,009.00
Page 2 of 2
Date SerNo. Transaction Details Reward Points Intl.# amount Amount (in`)
02/02/2026 12345678904 INFINITY PAYMENT RECEIVED, THANK YOU 0 2,009.00 CR
# International Spends
"""


def test_icici_card_logo_letterhead_side_panel_and_second_page():
    st = parse_text(ICICI_CARD_2026, "f1")
    assert st.format_id == "icici_card"
    assert [(str(t.amount), t.direction.value) for t in st.transactions] == [
        ("500.00", "debit"), ("300.00", "debit"), ("9.00", "debit"), ("2009.00", "credit")]
    assert st.transactions[1].description.startswith("AMAZON PAY")
    assert st.opening_balance == Decimal("200.00") and st.closing_balance == Decimal("-1000.00")
    from fincore.pipeline import reconcile
    reconcile(st)
    assert st.reconciled and st.credit_limit == Decimal("45000.00") and st.due_date == date(2026, 3, 5)


UNION_BANK_2026 = """DETAILS OF STATEMENT
Name & Address : Customer ID : 1234567890
TEST USER Account Number : 1234XXXXXXX5678 IFSC : UBIN0123456
STATEMENT OF ACCOUNT FOR THE PERIOD FROM 01-09-2026 TO 30-09-2026
SN Date Transaction Chq No Withdrawals Deposits Balance
1 05-09-2026 SMS Charges For Qtr ,2026 15.00 1,00,985.00 Cr
123456789012345:Interest
2 30-09-2026 1,200.50 1,02,185.50 Cr
Int.Pd:01-07-2026 to 30-
123456789012345 Tax:120.05
Total Debit : 15.00 Opening Balance : 1,01,000.00 Cr
Summary :
Total Credit : 1,200.50 Closing Balance : 1,02,185.50 Cr
"""


def test_union_bank_wrapped_notes_with_amounts():
    st = parse_text(UNION_BANK_2026, "f1")
    assert st.format_id == "indian_bank_savings"
    assert [(str(t.amount), t.direction.value) for t in st.transactions] == [("15.00", "debit"), ("1200.50", "credit")]
    from fincore.pipeline import reconcile
    reconcile(st)
    assert st.reconciled


def test_generic_reader_takes_a_single_row_month_with_balance_summary():
    one = UNION_BANK_2026.replace("2 30-09-2026 1,200.50 1,02,185.50 Cr\n", "").replace(
        "Closing Balance : 1,02,185.50", "Closing Balance : 1,00,985.00")
    st = parse_text(one, "f1")
    assert len(st.transactions) == 1 and st.closing_balance == Decimal("100985.00")
