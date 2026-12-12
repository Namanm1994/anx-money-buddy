"""Categorisation on RAW descriptions (before redaction, F8) + transfer detection (D2, D4).

Order inside `classify`:
 1. internal movements (card bill payments, self transfers, card-side repayments)
 2. income credits (salary, interest, cashback = income per F20)
 3. refunds / reversals (paired later in `pair_refunds_and_reversals`)
 4. investments (SIP / mutual fund)
 5. merchant map (explicit keys; fees and GST checked first)
 6. person-to-person UPI -> "Transfer to person"
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta

from fincore.models import AccountKind, Direction, Transaction, TxnKind


@dataclass(frozen=True)
class MerchantRule:
    key: str          # upper-case substring
    merchant: str
    category: str


# Checked top to bottom; more specific keys must come first ("AMAZON WEB" before "AMAZON").
MERCHANT_RULES: list[MerchantRule] = [
    MerchantRule("IGST", "Bank charges", "Fees & Charges"),
    MerchantRule("GST ON", "Bank charges", "Fees & Charges"),
    MerchantRule("LATE PAYMENT FEE", "Late payment fee", "Fees & Charges"),
    MerchantRule("FINANCE CHARGE", "Card interest", "Fees & Charges"),
    MerchantRule("ANNUAL FEE", "Card annual fee", "Fees & Charges"),
    MerchantRule("SMS CHARGES", "Bank charges", "Fees & Charges"),
    MerchantRule("FUEL SURCHARGE", "Fuel surcharge", "Fees & Charges"),
    MerchantRule("ATM WDL", "ATM withdrawal", "Cash"),
    MerchantRule("CASH WITHDRAWAL", "ATM withdrawal", "Cash"),
    MerchantRule("AMAZON WEB SERVICES", "AWS", "Subscriptions"),
    MerchantRule("AMAZON PRIME", "Amazon Prime", "Subscriptions"),
    MerchantRule("PRIMEVIDEO", "Amazon Prime", "Subscriptions"),
    MerchantRule("NETFLIX", "Netflix", "Subscriptions"),
    MerchantRule("SPOTIFY", "Spotify", "Subscriptions"),
    MerchantRule("YOUTUBE", "YouTube Premium", "Subscriptions"),
    MerchantRule("HOTSTAR", "Disney+ Hotstar", "Subscriptions"),
    MerchantRule("JIOCINEMA", "JioCinema", "Subscriptions"),
    MerchantRule("APPLE.COM", "Apple services", "Subscriptions"),
    MerchantRule("GOOGLE PLAY", "Google Play", "Subscriptions"),
    MerchantRule("CULTFIT", "Cult.fit", "Health"),
    MerchantRule("SWIGGY INSTAMART", "Swiggy Instamart", "Groceries"),
    MerchantRule("SWIGGY", "Swiggy", "Food & Dining"),
    MerchantRule("ZOMATO", "Zomato", "Food & Dining"),
    MerchantRule("BLINKIT", "Blinkit", "Groceries"),
    MerchantRule("ZEPTO", "Zepto", "Groceries"),
    MerchantRule("BIGBASKET", "BigBasket", "Groceries"),
    MerchantRule("DMART", "DMart", "Groceries"),
    MerchantRule("AMAZON", "Amazon", "Shopping"),
    MerchantRule("FLIPKART", "Flipkart", "Shopping"),
    MerchantRule("MYNTRA", "Myntra", "Shopping"),
    MerchantRule("AJIO", "Ajio", "Shopping"),
    MerchantRule("UBER", "Uber", "Transport"),
    MerchantRule("OLA", "Ola", "Transport"),
    MerchantRule("RAPIDO", "Rapido", "Transport"),
    MerchantRule("IRCTC", "IRCTC", "Travel"),
    MerchantRule("MAKEMYTRIP", "MakeMyTrip", "Travel"),
    MerchantRule("INDIGO", "IndiGo", "Travel"),
    MerchantRule("HPCL", "HPCL", "Fuel"),
    MerchantRule("BPCL", "BPCL", "Fuel"),
    MerchantRule("INDIAN OIL", "Indian Oil", "Fuel"),
    MerchantRule("AIRTEL", "Airtel", "Utilities"),
    MerchantRule("JIO", "Jio", "Utilities"),
    MerchantRule("BESCOM", "Electricity", "Utilities"),
    MerchantRule("ELECTRICITY", "Electricity", "Utilities"),
    MerchantRule("BROADBAND", "Broadband", "Utilities"),
    MerchantRule("APOLLO", "Apollo", "Health"),
    MerchantRule("PHARMEASY", "PharmEasy", "Health"),
    MerchantRule("LIC ", "LIC", "Insurance"),
    MerchantRule("INSURANCE", "Insurance", "Insurance"),
    MerchantRule("EMI", "Loan EMI", "EMI & Loans"),
    MerchantRule("LOAN", "Loan EMI", "EMI & Loans"),
    MerchantRule("BOOKMYSHOW", "BookMyShow", "Entertainment"),
    MerchantRule("PVR", "PVR", "Entertainment"),
    MerchantRule("UDEMY", "Udemy", "Education"),
    MerchantRule("COURSERA", "Coursera", "Education"),
    MerchantRule("RENT", "Rent", "Rent"),
]

# VPAs that belong to merchants (keeps payee names for these; others are people, F7)
MERCHANT_VPA_HINTS = ("@ybl", "@paytm", "@okaxis", "@icici", "@hdfcbank", "@axl", "@ibl", "@upi")
KNOWN_MERCHANT_VPAS = {
    "spotify@ybl", "netflix@icici", "swiggy@icici", "zomato@hdfcbank", "bigbasket@icici",
    "blinkit@axl", "zepto@ybl", "uber@axisbank", "airtel@paytm", "jio@okaxis",
    "bescom@ybl", "hotstar@icici", "youtube@okicici", "apollo@ybl", "cultfit@ybl",
}

LIABILITY_TAGS = ("CARD BILL PAYMENT", "CC PAYMENT", "CREDIT CARD PAYMENT", "CC BILL", "CARD PAYMENT")
SELF_TRANSFER_TAGS = ("SELF TRANSFER", "OWN ACCOUNT", "SELF A/C", "TO SELF")
CARD_REPAYMENT_TAGS = ("PAYMENT RECEIVED", "THANK YOU", "PAYMENT - THANK", "BBPS PAYMENT RECEIVED")
INCOME_TAGS = ("SALARY", "SAL CREDIT", "INTEREST CREDIT", "INT.PD", "INT PD", "DIVIDEND", "CASHBACK", "REWARD")
REFUND_TAGS = ("REFUND",)
REVERSAL_TAGS = ("REVERSAL", "REV-", "REVERSED")
INVEST_TAGS = ("MUTUAL FUND", "SIP ", " SIP", "NACH-MF", "ZERODHA", "GROWW", "KUVERA", "COIN BY")

_UPI = re.compile(r"^UPI[/-](?P<ref>[^/]*)/(?P<payee>[^/]*)/(?P<vpa>[^/]*)(?:/(?P<note>.*))?$", re.I)
_CARD_LAST4 = re.compile(r"(?:X{2,}|\*{2,})(\d{4})")
_PERSONISH = re.compile(r"^[A-Za-z]+(?: [A-Za-z]+){1,3}$")


def parse_upi(description: str) -> dict[str, str] | None:
    m = _UPI.match(description.strip())
    return {k: (v or "").strip() for k, v in m.groupdict().items()} if m else None


def is_merchant_vpa(vpa: str) -> bool:
    return vpa.lower() in KNOWN_MERCHANT_VPAS


_RULE_PATTERNS = [
    (re.compile(r"(?<![A-Z0-9])" + re.escape(r.key.strip()) + r"(?![A-Z])"), r) for r in MERCHANT_RULES
]


def match_merchant(text: str) -> MerchantRule | None:
    upper = text.upper()
    for pattern, rule in _RULE_PATTERNS:
        if pattern.search(upper):
            return rule
    return None


def card_last4_in(text: str) -> str | None:
    m = _CARD_LAST4.search(text.upper())
    return m.group(1) if m else None


def _has(text: str, tags: tuple[str, ...]) -> bool:
    return any(tag in text for tag in tags)


def classify(txn: Transaction) -> Transaction:
    desc = txn.description.upper()
    is_bank = txn.account_kind == AccountKind.SAVINGS
    debit = txn.direction == Direction.DEBIT

    def set_(kind: TxnKind, category: str, merchant: str | None = None) -> Transaction:
        txn.kind, txn.category, txn.merchant = kind, category, merchant
        return txn

    if is_bank and debit and _has(desc, LIABILITY_TAGS):
        return set_(TxnKind.LIABILITY_PAYMENT, "Transfers", "Card bill")
    if _has(desc, SELF_TRANSFER_TAGS):
        return set_(TxnKind.SELF_TRANSFER, "Transfers", "Own account")
    if txn.account_kind == AccountKind.CARD and not debit and _has(desc, CARD_REPAYMENT_TAGS):
        return set_(TxnKind.CARD_REPAYMENT, "Transfers", "Card bill")
    if not debit and _has(desc, REVERSAL_TAGS):
        return set_(TxnKind.REVERSAL, "Transfers")
    if not debit and _has(desc, REFUND_TAGS):
        rule = match_merchant(desc)
        return set_(TxnKind.REFUND, rule.category if rule else "Uncategorised", rule.merchant if rule else None)
    if not debit and _has(desc, INCOME_TAGS):
        return set_(TxnKind.INCOME, "Income", "Cashback" if "CASHBACK" in desc else None)
    if debit and _has(desc, INVEST_TAGS):
        return set_(TxnKind.INVESTMENT, "Investments", "Mutual funds")

    upi = parse_upi(txn.description)
    rule = match_merchant(desc)
    if not debit:
        return set_(TxnKind.OTHER_CREDIT, "Income", None)
    if upi and not is_merchant_vpa(upi["vpa"]) and not rule:
        note = (upi.get("note") or "").upper()
        if "RENT" in note:
            return set_(TxnKind.SPEND, "Rent", "Rent")
        if _PERSONISH.match(upi["payee"]):
            return set_(TxnKind.SPEND, "Transfer to person", None)
    if rule:
        return set_(TxnKind.SPEND, rule.category, rule.merchant)
    txn.category_source = "default"
    return set_(TxnKind.SPEND, "Uncategorised", None)


def pair_refunds_and_reversals(txns: list[Transaction], window_days: int = 60) -> None:
    """D2: reversals pair with their original debit and both drop; refunds net only
    against a matched merchant debit in the same account, else become plain credits."""
    debits = [t for t in txns if t.direction == Direction.DEBIT and t.kind == TxnKind.SPEND]
    used: set[str] = set()
    for t in sorted(txns, key=lambda x: x.date):
        if t.kind not in (TxnKind.REVERSAL, TxnKind.REFUND):
            continue
        window = timedelta(days=window_days)
        candidates = [
            d for d in debits
            if d.id not in used and d.account_id == t.account_id and d.date <= t.date
            and t.date - d.date <= window
        ]
        if t.kind == TxnKind.REVERSAL:
            match = next((d for d in reversed(candidates) if d.amount == t.amount), None)
            if match:
                used.add(match.id)
                match.kind = TxnKind.REVERSAL
                match.category = "Transfers"
            else:
                t.kind, t.category = TxnKind.OTHER_CREDIT, "Income"
            continue
        match = next((d for d in reversed(candidates) if t.merchant and d.merchant == t.merchant and d.amount >= t.amount), None)
        if match:
            t.category = match.category
        else:
            t.kind, t.category = TxnKind.OTHER_CREDIT, "Income"


def categorize_all(txns: list[Transaction]) -> list[Transaction]:
    for t in txns:
        classify(t)
    pair_refunds_and_reversals(txns)
    return txns


def missing_card_warnings(txns: list[Transaction], card_accounts: set[str]) -> list[str]:
    """F5: card bill payments to a card whose statements aren't loaded -> warn, don't guess."""
    have = {a.split("_")[-1] for a in card_accounts}
    missing: dict[str, int] = {}
    for t in txns:
        if t.kind == TxnKind.LIABILITY_PAYMENT:
            last4 = card_last4_in(t.description)
            key = last4 or "unknown"
            if last4 is None or last4 not in have:
                missing[key] = missing.get(key, 0) + 1
    return [
        f"Payments to card {'CARD_' + k if k != 'unknown' else '(unidentified)'} found but no statements for it: "
        "that card's spending is not in the totals." for k in sorted(missing)
    ]


PERSONISH = _PERSONISH
