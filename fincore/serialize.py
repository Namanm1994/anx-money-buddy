"""Statement <-> JSON for the sandbox boundary (D20). Rows coming back from the sandbox are
untrusted: `statement_from_dict` re-validates every field before anything is normalised."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation

from fincore.models import AccountKind, Direction, Statement, Transaction

MAX_ROWS = 5000


class SandboxOutputError(ValueError):
    pass


def statement_to_dict(st: Statement) -> dict:
    return {
        "account_id": st.account_id, "account_kind": str(st.account_kind), "institution": st.institution,
        "period_start": st.period_start.isoformat(), "period_end": st.period_end.isoformat(),
        "opening_balance": None if st.opening_balance is None else str(st.opening_balance),
        "closing_balance": None if st.closing_balance is None else str(st.closing_balance),
        "format_id": st.format_id, "currency": st.currency,
        "warnings": [str(w)[:200] for w in st.warnings[:10]],
        "holder_names": st.holder_names[:3],
        "due_date": st.due_date.isoformat() if st.due_date else None,
        "min_due": None if st.min_due is None else str(st.min_due),
        "credit_limit": None if st.credit_limit is None else str(st.credit_limit),
        "rows": [{"date": t.date.isoformat(), "description": t.description, "amount": str(t.amount),
                  "direction": str(t.direction), "balance": None if t.balance is None else str(t.balance)}
                 for t in st.transactions],
    }


def _dec(v, field: str, allow_none: bool = False) -> Decimal | None:
    if v is None and allow_none:
        return None
    try:
        return Decimal(str(v))
    except (InvalidOperation, TypeError) as exc:
        raise SandboxOutputError(f"bad {field}") from exc


def _currency(v) -> str:
    code = str(v or "INR").upper()
    if len(code) != 3 or not code.isalpha():
        raise SandboxOutputError("bad currency")
    return code


def statement_from_dict(d: dict, file_id: str) -> Statement:
    try:
        kind = AccountKind(d["account_kind"])
        account_id = str(d["account_id"])[:32]
        st = Statement(
            file_id=file_id, account_id=account_id, account_kind=kind, institution=str(d.get("institution", ""))[:80],
            period_start=date.fromisoformat(d["period_start"]), period_end=date.fromisoformat(d["period_end"]),
            opening_balance=_dec(d.get("opening_balance"), "opening_balance", True),
            closing_balance=_dec(d.get("closing_balance"), "closing_balance", True),
            format_id=str(d.get("format_id", ""))[:40],
            due_date=date.fromisoformat(d["due_date"]) if d.get("due_date") else None,
            min_due=_dec(d.get("min_due"), "min_due", True),
            credit_limit=_dec(d.get("credit_limit"), "credit_limit", True),
            currency=_currency(d.get("currency")),
        )
        warnings = d.get("warnings") or []
        if not isinstance(warnings, list):
            raise SandboxOutputError("bad warnings")
        st.warnings = [str(w)[:200] for w in warnings[:10]]
        names = d.get("holder_names") or []
        if not isinstance(names, list):
            raise SandboxOutputError("bad holder names")
        st.holder_names = [n for n in (str(x)[:60] for x in names[:3]) if re.fullmatch(r"[A-Za-z][A-Za-z.' \-]{2,59}", n)]
        for v in (st.min_due, st.credit_limit):
            if v is not None and v < 0:
                raise SandboxOutputError("negative card field")
        rows = d["rows"]
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            raise SandboxOutputError("bad rows")
        for i, r in enumerate(rows):
            amount = _dec(r["amount"], "amount")
            if amount is None or amount < 0:
                raise SandboxOutputError("negative amount")
            t = Transaction(account_id=account_id, account_kind=kind, date=date.fromisoformat(r["date"]),
                            description=str(r["description"])[:300], amount=amount,
                            direction=Direction(r["direction"]), file_id=file_id,
                            balance=_dec(r.get("balance"), "balance", True))
            t.assign_id(i)
            st.transactions.append(t)
    except SandboxOutputError:
        raise
    except (KeyError, ValueError, TypeError) as exc:
        raise SandboxOutputError("sandbox returned malformed statement") from exc
    return st
