"""Business vs person payees: shops keep their names and get a category; individuals stay tokens."""
from datetime import date
from decimal import Decimal

import pytest

from fincore.categorize import business_hint, categorize_all, match_merchant
from fincore.categorize_llm import merchant_key
from fincore.models import AccountKind, Direction, Transaction
from fincore.redact import Redactor


def _classify(desc: str, kind=AccountKind.SAVINGS) -> Transaction:
    t = Transaction("SAV_1", kind, date(2026, 6, 1), desc, Decimal("100"), Direction.DEBIT, "f")
    categorize_all([t])
    return t


# description, expected category, name must survive redaction?
CASES = [
    ("UPI/412345678901/ZOMATO/zomato@hdfcbank/Payment", "Food & Dining", "ZOMATO"),
    ("UPI/412345678902/UBER INDIA/uber.rides@axisbank/Ride", "Transport", "UBER INDIA"),
    ("UPI/412345678903/SHARMA GENERAL STORE/paytmqr28100@paytm/", "Groceries", "SHARMA GENERAL STORE"),
    ("UPI/412345678904/BLUE TOKAI COFFEE/bluetokai.42@icici/", "Food & Dining", "BLUE TOKAI COFFEE"),
    ("UPI/412345678905/Ravi Tiffin Centre/q81234567@ybl/", "Food & Dining", "Ravi Tiffin Centre"),
    ("UPI/412345678907/DR MEHTA CLINIC/drmehta@okhdfcbank/", "Health", "DR MEHTA CLINIC"),
    ("UPI/412345678910/DR S RAO/srao@okicici/", "Health", "DR S RAO"),
    ("UPI/412345678911/SHREE BALAJI MEDICALS/sbm@ybl/", "Health", "SHREE BALAJI MEDICALS"),
    ("UPI/412345678912/HP PETROL PUMP/hppump@ybl/", "Fuel", "HP PETROL PUMP"),
    ("UPI/412345678913/KRISHNA ENTERPRISES/ke.1@okaxis/", "Uncategorised", "KRISHNA ENTERPRISES"),
    ("UPI/412345678909/GUPTA JI/gpay-11223344556@okbizaxis/", "Uncategorised", "GUPTA JI"),  # merchant QR VPA
    ("POS 4521XXXX1234 BLUE TOKAI COFFEE BANGALORE", "Food & Dining", "BLUE TOKAI COFFEE"),
    ("POS 4521XXXX1234 DECATHLON SPORTS", "Shopping", "DECATHLON"),
    ("POS 4521XXXX1234 THIRD WAVE ROASTERS", "Uncategorised", "THIRD WAVE ROASTERS"),
    ("IMPS-412345-KRISHNA ENTERPRISES-", "Uncategorised", "KRISHNA ENTERPRISES"),
]


@pytest.mark.parametrize("desc,category,name", CASES)
def test_businesses_keep_name_and_category(desc, category, name):
    t = _classify(desc)
    assert t.category == category, (desc, t.category)
    redacted = Redactor().redact(desc)
    assert name in redacted and "[PERSON" not in redacted, redacted


PEOPLE = [
    "UPI/412345678906/RAHUL SHARMA/rahul.s@okaxis/",
    "UPI/412345678908/ANIL VERMA/9876543210@ybl/",
    "UPI/412345678914/MARTIN DSOUZA/martin.d@oksbi/",       # MART inside MARTIN is not a shop word
    "UPI/412345678915/CHAITANYA REDDY/chaitu@okhdfcbank/",  # CHAI inside CHAITANYA
    "UPI/412345678916/SPANDANA RAO/spandana@ybl/",          # SPA inside SPANDANA
    "UPI/412345678917/BARBARA PINTO/bpinto@okicici/",       # BAR inside BARBARA
]


@pytest.mark.parametrize("desc", PEOPLE)
def test_people_stay_private(desc):
    t = _classify(desc)
    assert t.category == "Transfer to person" and t.merchant is None
    redacted = Redactor().redact(desc)
    assert "[PERSON_1]" in redacted
    payee = desc.split("/")[2]
    assert payee.split()[0] not in redacted


def test_neft_to_person_is_a_transfer_and_tokenised():
    t = _classify("NEFT-N123457-SUNITA DEVI-")
    assert t.category == "Transfer to person"
    assert Redactor().redact("NEFT-N123457-SUNITA DEVI-") == "NEFT-N123457-[PERSON_1]-"


def test_rent_note_still_wins():
    assert _classify("UPI/412345678906/RAMESH KUMAR/ramesh.k@okaxis/rent").category == "Rent"


def test_business_hint_unsure_means_person():
    assert business_hint("RAHUL SHARMA") == (False, None)
    assert business_hint("RAHUL SHARMA", "9876543210@ybl") == (False, None)
    assert business_hint("ANY NAME", "paytmqr281005050101@paytm") == (True, None)


def test_merchant_key_drops_masks_handles_and_repeats():
    assert merchant_key("POS 4521XXXX1234 THIRD WAVE ROASTERS") == "THIRD WAVE ROASTERS"
    assert merchant_key("UPI/[REF]/ZOMATO/zomato@hdfcbank/Payment") == "ZOMATO"
    assert merchant_key("UPI/[REF]/[PERSON_1]/[UPI_1]") is None


@pytest.mark.parametrize("desc,merchant", [
    ("POS XXXX1234 DOMINOS PIZZA", "Domino's"), ("UPI/1/NYKAA/nykaa@ybl/", "Nykaa"),
    ("POS XXXX1234 TATA 1MG", "Tata 1mg"), ("ECOM GOIBIBO BOOKING", "Goibibo"),
    ("BILLPAY TATA POWER", "Tata Power"), ("ACH BAJAJ FINANCE EMI", "Bajaj Finance"),
])
def test_new_merchant_rules(desc, merchant):
    assert match_merchant(desc).merchant == merchant


@pytest.mark.parametrize("desc", ["UPI/1/COCA COLA/x@ybl/", "PREMIUM CHARGES", "EMIRATES AIRLINE", "LICIOUS ORDER"])
def test_short_keys_do_not_misfire(desc):
    rule = match_merchant(desc)
    assert rule is None or rule.merchant not in ("Ola", "Loan EMI", "LIC")
