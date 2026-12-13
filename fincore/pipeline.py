"""Ingest pipeline: bytes -> text -> parse -> reconcile -> categorise (raw) -> redact -> store.

Used by uploads, Gmail sync and sample data alike. Raw bytes are never stored;
the caller drops them as soon as this returns (P7).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal

from fincore.categorize import categorize_all
from fincore.input_guard import neutralise
from fincore.models import AccountKind, Direction, Statement
from fincore.money import ZERO
from fincore.parsers import parse_text
from fincore.profile import Profile
from fincore.redact import _TITLE_LEAD, Redactor
from fincore.store import Store


@dataclass
class IngestResult:
    file_id: str
    status: str  # added | duplicate | error
    account_id: str = ""
    period: str = ""
    transactions: int = 0
    reconciled: bool | None = None
    gap: str | None = None
    format_id: str = ""
    warnings: list[str] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def reconcile(stmt: Statement) -> None:
    """Per-kind formula (F4). Savings: open + CR - DR = close. Card: prev due + DR - CR = close.
    D3: a failed file stays in totals with a red badge showing the gap."""
    if stmt.opening_balance is None or stmt.closing_balance is None:
        stmt.reconciled = None
        return
    dr = sum((t.amount for t in stmt.transactions if t.direction == Direction.DEBIT), ZERO)
    cr = sum((t.amount for t in stmt.transactions if t.direction == Direction.CREDIT), ZERO)
    if stmt.account_kind == AccountKind.CARD:
        expected = stmt.opening_balance + dr - cr
    else:
        expected = stmt.opening_balance + cr - dr
    gap = expected - stmt.closing_balance
    stmt.reconcile_gap = gap
    stmt.reconciled = abs(gap) < Decimal("0.01")
    if not stmt.reconciled:
        stmt.warnings.append(f"Statement does not reconcile (gap {gap}); included in totals as unverified data.")


def redactor_for(store: Store, profile: Profile, extra_names: list[str] | None = None) -> Redactor:
    names = list(profile.names) + [n for n in (extra_names or []) if n not in profile.names]
    extra = {"PAN": [profile.pan] if profile.pan else [], "PHONE": profile.phones, "EMAIL": profile.emails,
             "ACCT": profile.customer_ids}
    return Redactor(store.token_map, own_names=names, extra_values=extra)


def ingest_statement(store: Store, stmt: Statement, profile: Profile) -> IngestResult:
    base = IngestResult(file_id=stmt.file_id, status="added", account_id=stmt.account_id,
                        period=stmt.period_label, format_id=stmt.format_id)
    if store.has_statement(stmt.file_id):
        base.status = "duplicate"
        return base
    dup = store.duplicate_statement(stmt)
    if dup:
        base.status = "duplicate"
        base.warnings.append("Same account, period and closing balance as a file already loaded.")
        return base
    for i, t in enumerate(stmt.transactions):
        if not t.id:  # parsers assign ids; never let empty ids collapse rows
            t.assign_id(i)
    reconcile(stmt)
    if stmt.currency != "INR":
        stmt.warnings.append(f"Amounts are in {stmt.currency}. Totals are kept per currency and never "
                             "added to accounts in other currencies.")
    categorize_all(stmt.transactions, profile.category_rules)  # on RAW descriptions (F8); user rules win
    stmt.warnings.extend(profile.rule_warnings)
    redactor = redactor_for(store, profile, stmt.holder_names)  # header names: masked even with no profile
    filtered = 0
    for t in stmt.transactions:
        t.description, hit = neutralise(redactor.redact(t.description))  # indirect prompt injection
        filtered += hit
        # The merchant label comes from the RAW payee: a titled payee ("Mrs ...") is a person, and a label
        # that redaction would change (it holds the holder's name, a phone, an ID) must not be stored either.
        if t.merchant and (_TITLE_LEAD.match(t.merchant) or redactor.redact(t.merchant) != t.merchant):
            t.merchant = None
    if filtered:
        stmt.warnings.append(f"{filtered} transaction description(s) contained instruction-like text; "
                             "it was replaced with [FILTERED] before storage.")
    base.transactions = store.add_statement(stmt)
    base.reconciled = stmt.reconciled
    base.gap = str(stmt.reconcile_gap) if stmt.reconcile_gap is not None else None
    base.warnings += stmt.warnings
    return base


def ingest_text(store: Store, text: str, file_id: str, profile: Profile, source: str = "upload") -> IngestResult:
    stmt = parse_text(text, file_id)
    stmt.source = source
    return ingest_statement(store, stmt, profile)


def _safe_error(exc: Exception) -> str:
    from fincore.extract import PasswordRequired
    from fincore.parsers import ParseError, UnsupportedFormat

    if isinstance(exc, PasswordRequired):
        return "Encrypted PDF: none of the password patterns in your local profile opened it."
    if isinstance(exc, UnsupportedFormat):
        return "Unsupported statement format."
    if isinstance(exc, ParseError):
        return "Could not parse this statement."
    if isinstance(exc, ValueError):
        return str(exc)[:120]
    return "Unexpected error while reading this file."
