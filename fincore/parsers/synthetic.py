"""Parser for the project's own synthetic statement format (v1).

This is the format the sample-data generator renders to text/PDF. It is
deliberately simple so the hosted demo works before real bank formats (P3).

    SYNTHETIC STATEMENT v1
    INSTITUTION: Demo Bank
    ACCOUNT TYPE: SAVINGS            (or CARD)
    ACCOUNT: XXXXXXXX4821
    PERIOD: 2026-06-01 TO 2026-06-30
    OPENING BALANCE: 85,000.00       (card: previous amount due)
    CLOSING BALANCE: 92,113.00       (card: total amount due)
    PAYMENT DUE DATE: 2026-07-18     (card only, optional)
    MINIMUM AMOUNT DUE: 4,605.65     (card only, optional)
    CREDIT LIMIT: 2,00,000.00        (card only, optional)
    TXN | 2026-06-01 | UPI/.../SPOTIFY/spotify@ybl/Payment | 119.00 |
    TXN | 2026-06-02 | NEFT SALARY ACME LTD |  | 1,20,000.00
"""
from __future__ import annotations

import re
from datetime import date

from fincore.models import AccountKind, Direction, Statement, Transaction
from fincore.money import to_decimal
from fincore.parsers.base import ParseError, StatementParser, register

HEADER = "SYNTHETIC STATEMENT v1"
_FIELD = re.compile(r"^\s*([A-Z ]+):\s*(.+?)\s*$")
_PERIOD = re.compile(r"(\d{4}-\d{2}-\d{2})\s+TO\s+(\d{4}-\d{2}-\d{2})", re.I)


def account_label(kind: AccountKind, number: str) -> str:
    digits = re.sub(r"\D", "", number)
    prefix = {AccountKind.SAVINGS: "SAV", AccountKind.CARD: "CARD"}.get(kind, "INV")
    return f"{prefix}_{digits[-4:] or 'XXXX'}"


class SyntheticParser(StatementParser):
    format_id = "synthetic_v1"
    label = "Synthetic statement (demo format)"

    def detect(self, text: str) -> bool:
        return HEADER in text[:500]

    def parse(self, text: str, file_id: str) -> Statement:
        fields: dict[str, str] = {}
        rows: list[list[str]] = []
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("TXN |") or stripped.startswith("TXN|"):
                parts = [p.strip() for p in stripped.split("|")]
                while len(parts) < 5:
                    parts.append("")
                if parts[1].upper() != "DATE":  # column header
                    rows.append(parts[1:5])
                continue
            m = _FIELD.match(stripped)
            if m:
                fields[m.group(1).strip()] = m.group(2)
        try:
            kind = AccountKind(fields["ACCOUNT TYPE"].strip().lower())
            pm = _PERIOD.search(fields["PERIOD"])
            if not pm:
                raise ParseError("bad PERIOD line")
            start, end = date.fromisoformat(pm.group(1)), date.fromisoformat(pm.group(2))
            account_id = account_label(kind, fields["ACCOUNT"])
        except (KeyError, ValueError) as exc:
            raise ParseError(f"missing or bad header field: {exc}") from exc

        stmt = Statement(
            file_id=file_id,
            account_id=account_id,
            account_kind=kind,
            institution=fields.get("INSTITUTION", "Unknown"),
            period_start=start,
            period_end=end,
            opening_balance=to_decimal(fields.get("OPENING BALANCE")),
            closing_balance=to_decimal(fields.get("CLOSING BALANCE")),
        )
        if kind == AccountKind.CARD:
            try:
                due = fields.get("PAYMENT DUE DATE")
                stmt.due_date = date.fromisoformat(due.strip()) if due else None
            except ValueError as exc:
                raise ParseError("bad PAYMENT DUE DATE") from exc
            if fields.get("MINIMUM AMOUNT DUE"):
                stmt.min_due = to_decimal(fields["MINIMUM AMOUNT DUE"])
            if fields.get("CREDIT LIMIT"):
                stmt.credit_limit = to_decimal(fields["CREDIT LIMIT"])
        for d, desc, debit, credit in rows:
            debit_amt, credit_amt = to_decimal(debit), to_decimal(credit)
            if (debit_amt > 0) == (credit_amt > 0):
                raise ParseError(f"row needs exactly one of debit/credit: {desc[:30]}")
            stmt.transactions.append(Transaction(
                account_id=account_id,
                account_kind=kind,
                date=date.fromisoformat(d),
                description=desc,
                amount=debit_amt if debit_amt > 0 else credit_amt,
                direction=Direction.DEBIT if debit_amt > 0 else Direction.CREDIT,
                file_id=file_id,
            ))
        return stmt


register(SyntheticParser())
