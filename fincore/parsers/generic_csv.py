"""Generic CSV export parser (date, description, debit, credit[, balance]).

Optional metadata comment lines before the header:
    # account_type: savings | card
    # account: XXXX1234
    # institution: Some Bank
    # opening_balance: 1000.00
    # closing_balance: 2000.00
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime

from fincore.models import AccountKind, Direction, Statement, Transaction
from fincore.money import to_decimal
from fincore.parsers.base import ParseError, StatementParser, register
from fincore.parsers.synthetic import account_label

_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y", "%d %b %Y", "%d-%b-%Y")


def parse_date(raw: str) -> date:
    raw = raw.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ParseError(f"unrecognised date {raw!r}")


def _split(text: str) -> tuple[dict[str, str], list[str]]:
    meta: dict[str, str] = {}
    body: list[str] = []
    for line in text.splitlines():
        if line.startswith("#"):
            key, _, value = line[1:].partition(":")
            meta[key.strip().lower()] = value.strip()
        elif line.strip():
            body.append(line)
    return meta, body


class GenericCsvParser(StatementParser):
    format_id = "generic_csv"
    label = "CSV export (date, description, debit, credit)"

    def detect(self, text: str) -> bool:
        _, body = _split(text[:2000])
        if not body:
            return False
        header = body[0].lower()
        return "date" in header and "description" in header and "debit" in header and "credit" in header

    def parse(self, text: str, file_id: str) -> Statement:
        meta, body = _split(text)
        reader = csv.DictReader(io.StringIO("\n".join(body)))
        kind = AccountKind(meta.get("account_type", "savings").lower())
        account_id = account_label(kind, meta.get("account", "0000"))
        txns: list[Transaction] = []
        for row in reader:
            row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
            debit, credit = to_decimal(row.get("debit")), to_decimal(row.get("credit"))
            if debit == 0 and credit == 0:
                continue
            txns.append(Transaction(
                account_id=account_id, account_kind=kind, date=parse_date(row["date"]),
                description=row.get("description", ""),
                amount=debit if debit > 0 else credit,
                direction=Direction.DEBIT if debit > 0 else Direction.CREDIT,
                balance=to_decimal(row["balance"]) if row.get("balance") else None,
                file_id=file_id,
            ))
        if not txns:
            raise ParseError("no transactions found")
        dates = [t.date for t in txns]
        opening = to_decimal(meta["opening_balance"]) if "opening_balance" in meta else None
        closing = to_decimal(meta["closing_balance"]) if "closing_balance" in meta else None
        return Statement(
            file_id=file_id, account_id=account_id, account_kind=kind,
            institution=meta.get("institution", "Unknown"),
            period_start=min(dates), period_end=max(dates),
            opening_balance=opening, closing_balance=closing, transactions=txns,
        )


register(GenericCsvParser())
