"""Facts: every number a tool returns is `{id, value, display}` (D12).

A FactSheet lives for ONE chat turn or one report run (D13). The LLM may only cite
numbers as `{f3}` placeholders; code swaps in the exact `display` string.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from fincore.money import format_money, format_pct


@dataclass(frozen=True)
class Fact:
    id: str
    value: str
    display: str
    label: str
    kind: str  # money | percent | count | date | month | number


MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August",
               "September", "October", "November", "December"]


def month_display(ym: str) -> str:
    y, m = ym.split("-")
    return f"{MONTH_NAMES[int(m) - 1]} {y}"


class FactSheet:
    def __init__(self, prefix: str = "f"):
        self.prefix = prefix
        self.currency = "INR"  # set per tool call / dashboard from the accounts in scope (Store.in_currency)
        self.facts: dict[str, Fact] = {}
        self.months: set[str] = set()  # YYYY-MM periods returned this turn (date check, D12)
        self._n = 0

    def _add(self, value: str, display: str, label: str, kind: str) -> dict:
        self._n += 1
        fid = f"{self.prefix}{self._n}"
        self.facts[fid] = Fact(fid, value, display, label, kind)
        return {"id": fid, "value": value, "display": display}

    def money(self, v: Decimal, label: str) -> dict:
        return self._add(str(v), format_money(v, self.currency), label, "money")

    def percent(self, v: Decimal, label: str) -> dict:
        return self._add(str(v), format_pct(v), label, "percent")

    def count(self, n: int, label: str) -> dict:
        return self._add(str(n), str(n), label, "count")

    def number(self, v: Decimal, label: str, suffix: str = "") -> dict:
        return self._add(str(v), f"{v}{suffix}", label, "number")

    def day(self, d: date, label: str) -> dict:
        self.months.add(d.strftime("%Y-%m"))
        return self._add(d.isoformat(), d.strftime("%d %b %Y"), label, "date")

    def month(self, ym: str, label: str = "month") -> dict:
        self.months.add(ym)
        return self._add(ym, month_display(ym), label, "month")

    def note_months(self, months: list[str]) -> None:
        self.months.update(months)

    def get(self, fid: str) -> Fact | None:
        return self.facts.get(fid)

    def __len__(self) -> int:
        return len(self.facts)

    def as_list(self) -> list[dict]:
        return [{"id": f.id, "label": f.label, "display": f.display, "value": f.value, "kind": f.kind}
                for f in self.facts.values()]

    def digest(self) -> str:
        import hashlib
        body = "|".join(f"{f.label}={f.value}" for f in self.facts.values())
        return hashlib.sha256(body.encode()).hexdigest()[:16]
