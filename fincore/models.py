"""Core data model.

Amounts are always positive Decimals; `direction` says which way money moved
from the account's own point of view (D2):
  savings account: debit = money left the account, credit = money arrived
  card account:    debit = a charge on the card,   credit = payment/refund to the card
`kind` says how the row counts in analytics.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum


class AccountKind(StrEnum):
    SAVINGS = "savings"
    CARD = "card"
    INVESTMENT = "investment"


class Direction(StrEnum):
    DEBIT = "debit"
    CREDIT = "credit"


class TxnKind(StrEnum):
    SPEND = "spend"                    # counts as expenditure
    INCOME = "income"                  # salary, interest, cashback (F20)
    REFUND = "refund"                  # nets against a matched merchant only (D2)
    LIABILITY_PAYMENT = "liability_payment"  # bank -> card bill; NOT spend (D2)
    CARD_REPAYMENT = "card_repayment"  # the same payment seen on the card side
    SELF_TRANSFER = "self_transfer"    # own account to own account
    INVESTMENT = "investment"          # SIP / MF purchase: saved, not spent
    REVERSAL = "reversal"              # paired with its original and dropped
    OTHER_CREDIT = "other_credit"      # unmatched refunds and unknown credits


CATEGORIES = [
    "Food & Dining", "Groceries", "Shopping", "Subscriptions", "Utilities", "Rent",
    "Transport", "Fuel", "Travel", "Health", "Insurance", "EMI & Loans", "Education",
    "Entertainment", "Fees & Charges", "Transfer to person", "Cash", "Investments",
    "Income", "Transfers", "Uncategorised",
]


@dataclass
class Transaction:
    account_id: str
    account_kind: AccountKind
    date: date
    description: str
    amount: Decimal
    direction: Direction
    file_id: str
    balance: Decimal | None = None
    kind: TxnKind = TxnKind.SPEND
    category: str = "Uncategorised"
    merchant: str | None = None
    category_source: str = "rule"  # rule | ai_suggested | default
    id: str = ""

    def __post_init__(self) -> None:
        if self.amount < 0:
            raise ValueError("amount must be positive; use direction")

    def assign_id(self, ordinal: int) -> None:
        key = f"{self.file_id}|{self.account_id}|{self.date.isoformat()}|{self.amount}|{self.direction}|{ordinal}"
        self.id = "t" + hashlib.sha1(key.encode()).hexdigest()[:10]

    @property
    def month(self) -> str:
        return self.date.strftime("%Y-%m")


@dataclass
class Statement:
    file_id: str
    account_id: str
    account_kind: AccountKind
    institution: str
    period_start: date
    period_end: date
    opening_balance: Decimal | None
    closing_balance: Decimal | None
    transactions: list[Transaction] = field(default_factory=list)
    source: str = "upload"  # upload | sample | gmail
    format_id: str = ""
    reconciled: bool | None = None
    reconcile_gap: Decimal | None = None
    warnings: list[str] = field(default_factory=list)
    # card statements only (printed on every card statement): payment due date, minimum due, credit limit.
    # Total amount due = closing_balance.
    due_date: date | None = None
    min_due: Decimal | None = None
    credit_limit: Decimal | None = None
    currency: str = "INR"  # ISO 4217, from the document text when it shows one (parsers/currency.py)
    currency_source: str = "default"
    holder_names: list[str] = field(default_factory=list)  # from the header, only to mask them (not stored)  # default = the bank's usual currency; field = read from a currency field

    @property
    def period_label(self) -> str:
        return f"{self.period_start.isoformat()} to {self.period_end.isoformat()}"


def make_file_id(content: bytes) -> str:
    return "f" + hashlib.sha256(content).hexdigest()[:12]
