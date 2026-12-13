"""Read-only analysis tools (status.md 2e). One implementation shared by the
dashboard REST API, the chat agent, the report and the MCP server.

Every tool does its own arithmetic and returns numbers only as facts
`{id, value, display}`, plus a `source` object (D9). No tool writes data.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from statistics import median
from typing import Any, Callable

from fincore.categorize import missing_card_warnings
from fincore.facts import FactSheet, month_display
from fincore.models import AccountKind, Direction, Transaction, TxnKind
from fincore.money import ZERO, currency_symbol, largest_remainder_pcts, pct, q2
from fincore.store import CurrencyView, Store

TXN_CAP = 50
RECURRING_CATEGORIES = {"Subscriptions", "Utilities", "Rent", "EMI & Loans", "Insurance", "Health", "Education"}
OVERLAP_GROUPS = {
    "Video streaming": {"Netflix", "Amazon Prime", "Disney+ Hotstar", "JioCinema", "YouTube Premium"},
    "Music streaming": {"Spotify", "YouTube Premium", "Apple services"},
}


# ---------------------------------------------------------------- helpers
@dataclass
class Ctx:
    """Analytics context. The store is always narrowed to ONE currency (Store.in_currency), so no tool
    ever adds amounts in different currencies; facts are formatted in that currency."""
    store: Store | CurrencyView
    facts: FactSheet

    def __post_init__(self) -> None:
        if not isinstance(self.store, CurrencyView):
            self.store = self.store.in_currency()
        self.facts.currency = self.store.currency

    @property
    def currency(self) -> str:
        return self.store.currency

    def txns(self) -> list[Transaction]:
        return self.store.transactions()


def currency_meta(view: CurrencyView) -> dict:
    """What a result's amounts are in, and a plain note when other currencies exist but are not included."""
    out: dict = {"currency": {"code": view.currency, "symbol": currency_symbol(view.currency).strip()},
                 "currencies": view.currencies() or [view.currency]}
    others = view.other_currencies()
    if others:
        accts = view.account_currencies()
        other_accts = sorted(a for a, c in accts.items() if c in others)
        out["currency_note"] = (f"These totals cover your {view.currency} accounts only. Your "
                                f"{', '.join(others)} accounts ({', '.join(other_accts)}) are kept separate: "
                                "amounts in different currencies are never added together.")
    return out


def _month_of(d: date) -> str:
    return d.strftime("%Y-%m")


def _months_between(a: str, b: str) -> list[str]:
    y, m = map(int, a.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= b:
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def _source(txns: list[Transaction], statements: list[dict], computed_by: str) -> dict:
    file_ids = sorted({t.file_id for t in txns})
    periods = sorted({f"{s['period_start']} to {s['period_end']}" for s in statements if s["file_id"] in file_ids})
    ids = [t.id for t in txns]
    return {"file_ids": file_ids, "statement_periods": periods, "txn_ids": ids[:TXN_CAP],
            "truncated": len(ids) > TXN_CAP, "computed_by": computed_by}


def spend_amount(t: Transaction) -> Decimal:
    """Signed contribution to expenditure: purchases add, matched refunds subtract (D2)."""
    if t.kind == TxnKind.SPEND and t.direction == Direction.DEBIT:
        return t.amount
    if t.kind == TxnKind.REFUND:
        return -t.amount
    return ZERO


def is_income(t: Transaction) -> bool:
    return t.direction == Direction.CREDIT and t.kind in (TxnKind.INCOME, TxnKind.OTHER_CREDIT)


def coverage_months(store: Store) -> tuple[list[str], list[str]]:
    """(all months touched, complete months). A month is complete when every account
    that has data has statements covering the whole calendar month (F12)."""
    stmts = store.statements()
    if not stmts:
        return [], []
    by_acct: dict[str, list[tuple[date, date]]] = defaultdict(list)
    for s in stmts:
        by_acct[s["account_id"]].append((date.fromisoformat(s["period_start"]), date.fromisoformat(s["period_end"])))
    first = min(p[0] for ps in by_acct.values() for p in ps)
    last = max(p[1] for ps in by_acct.values() for p in ps)
    months = _months_between(_month_of(first), _month_of(last))
    complete = []
    for ym in months:
        y, m = map(int, ym.split("-"))
        start = date(y, m, 1)
        end = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1))
        if all(_covers(periods, start, end) for periods in by_acct.values()):
            complete.append(ym)
    return months, complete


def _covers(periods: list[tuple[date, date]], start: date, end: date) -> bool:
    day = start
    for ps, pe in sorted(periods):
        if ps > day:
            return False
        if pe >= day:
            day = pe + timedelta(days=1)
        if day > end:
            return True
    return day > end


def resolve_period(store: Store, period: str | None) -> list[str]:
    """'all' | 'latest' | 'YYYY-MM' | 'YYYY-MM:YYYY-MM' | 'last_N_months' -> list of months."""
    months, complete = coverage_months(store)
    if not months:
        return []
    p = (period or "all").strip().lower()
    if p in ("all", ""):
        return months
    if p == "latest":
        return [(complete or months)[-1]]
    if p.startswith("last_") and p.endswith("_months"):
        n = int(p.split("_")[1])
        pool = complete or months
        return pool[-n:]
    if ":" in p:
        a, b = p.split(":", 1)
        return [m for m in _months_between(a, b) if m in months]
    if len(p) == 7 and p[4] == "-":
        return [p] if p in months else []
    raise ValueError("period must be 'all', 'latest', 'YYYY-MM', 'YYYY-MM:YYYY-MM' or 'last_N_months'")


# ---------------------------------------------------------------- tools
def list_data_coverage(ctx: Ctx) -> dict:
    """Accounts and months present, gaps, missing cards, incomplete months."""
    stmts = ctx.store.statements()
    txns = ctx.txns()
    months, complete = coverage_months(ctx.store)
    f = ctx.facts
    f.note_months(months)
    accounts: dict[str, dict] = {}
    for s in stmts:
        a = accounts.setdefault(s["account_id"], {"account_id": s["account_id"], "kind": s["account_kind"],
                                                 "institution": s["institution"], "months": set(), "unverified_files": 0})
        ps, pe = date.fromisoformat(s["period_start"]), date.fromisoformat(s["period_end"])
        a["months"].update(_months_between(_month_of(ps), _month_of(pe)))
        if s["reconciled"] is False:
            a["unverified_files"] += 1
    acct_list = []
    for a in accounts.values():
        own = sorted(a["months"])
        gaps = [m for m in _months_between(own[0], own[-1]) if m not in a["months"]] if own else []
        acct_list.append({
            "account_id": a["account_id"], "kind": a["kind"], "institution": a["institution"],
            "months": [month_display(m) for m in own], "gaps": [month_display(m) for m in gaps],
            "unverified_files": a["unverified_files"],
        })
    card_accounts = {a["account_id"] for a in acct_list if a["kind"] == AccountKind.CARD}
    warnings = missing_card_warnings(txns, card_accounts)
    if any(a["unverified_files"] for a in acct_list):
        warnings.append("Some statements do not reconcile; totals include unverified data.")
    return {
        "accounts": acct_list,
        "months": [f.month(m, "month with data") for m in months],
        "complete_months": [month_display(m) for m in complete],
        "incomplete_months": [month_display(m) for m in months if m not in complete],
        "transaction_count": f.count(len(txns), "transactions loaded"),
        "holdings_loaded": bool(ctx.store.holdings()),
        "warnings": warnings,
        "source": _source(txns, stmts, "list_data_coverage"),
    }


def _category_totals(txns: list[Transaction]) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for t in txns:
        amt = spend_amount(t)
        if amt:
            totals[t.category] += amt
    # never negative (F20): an unmatched refund can't push a category below zero
    return {k: v for k, v in totals.items() if v > 0}


def get_spend_summary(ctx: Ctx, period: str = "all") -> dict:
    months = resolve_period(ctx.store, period)
    f = ctx.facts
    f.note_months(months)
    all_txns = ctx.txns()
    txns = [t for t in all_txns if _month_of(t.date) in months and spend_amount(t)]
    totals = _category_totals(txns)
    total = sum(totals.values(), ZERO)
    ordered = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    shares = largest_remainder_pcts([v for _, v in ordered])

    prev_totals: dict[str, Decimal] = {}
    prev_month = None
    if len(months) == 1:
        all_months, _ = coverage_months(ctx.store)
        idx = all_months.index(months[0])
        if idx > 0:
            prev_month = all_months[idx - 1]
            prev_totals = _category_totals([t for t in all_txns if _month_of(t.date) == prev_month])

    categories = []
    for (cat, amt), share in zip(ordered, shares):
        row: dict[str, Any] = {"category": cat, "amount": f.money(amt, f"{cat} spend"),
                               "share": f.percent(share, f"{cat} share of spend")}
        if prev_month is not None:
            before = prev_totals.get(cat, ZERO)
            row["change_vs_prev_month"] = f.money(amt - before, f"{cat} change vs {month_display(prev_month)}")
        categories.append(row)

    merchants: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for t in txns:
        if t.merchant:
            merchants[t.merchant] += spend_amount(t)
    top = sorted(((m, v) for m, v in merchants.items() if v > 0), key=lambda kv: kv[1], reverse=True)[:5]
    uncategorised = totals.get("Uncategorised", ZERO)
    return {
        "period": [month_display(m) for m in months],
        "total_spend": f.money(total, "total spend"),
        "monthly_average": f.money(q2(total / len(months)) if months else ZERO, "average monthly spend"),
        "categories": categories,
        "top_merchants": [{"merchant": m, "amount": f.money(v, f"{m} spend")} for m, v in top],
        "uncategorised_share": f.percent(pct(uncategorised, total), "uncategorised share of spend"),
        "previous_month": month_display(prev_month) if prev_month else None,
        "source": _source(txns, ctx.store.statements(), "get_spend_summary"),
    }


def _flow(txns: list[Transaction]) -> dict[str, Decimal]:
    income = sum((t.amount for t in txns if is_income(t)), ZERO)
    spend = sum((spend_amount(t) for t in txns), ZERO)
    liabilities = sum((t.amount for t in txns if t.kind == TxnKind.LIABILITY_PAYMENT), ZERO)
    invested = sum((t.amount for t in txns if t.kind == TxnKind.INVESTMENT), ZERO)
    return {"income": income, "spend": spend, "liabilities_paid": liabilities, "invested": invested,
            "net": income - spend}


def get_cash_flow(ctx: Ctx, period: str = "all") -> dict:
    """Income, spend, liabilities paid (card bills, not spend: D2), invested, net, savings rate."""
    months = resolve_period(ctx.store, period)
    f = ctx.facts
    f.note_months(months)
    txns = [t for t in ctx.txns() if _month_of(t.date) in months]
    by_month = []
    for m in months:
        fl = _flow([t for t in txns if _month_of(t.date) == m])
        label = month_display(m)
        by_month.append({
            "month": f.month(m), "income": f.money(fl["income"], f"income {label}"),
            "spend": f.money(fl["spend"], f"spend {label}"),
            "liabilities_paid": f.money(fl["liabilities_paid"], f"card bills paid {label}"),
            "invested": f.money(fl["invested"], f"invested {label}"),
            "net": f.money(fl["net"], f"net cash flow {label}"),
            **({"overspent": f.money(-fl["net"], f"spent more than earned {label}")} if fl["net"] < 0 else {}),
        })
    tot = _flow(txns)
    return {
        "period": [month_display(m) for m in months],
        "income": f.money(tot["income"], "total income"),
        "spend": f.money(tot["spend"], "total spend"),
        "liabilities_paid": f.money(tot["liabilities_paid"], "card bills paid (not counted as spend)"),
        "invested": f.money(tot["invested"], "total invested"),
        "net_cash_flow": f.money(tot["net"], "net cash flow (income minus spend)"),
        # Never a negative "saved": when spending is above income, say by how much instead (added 2026-12-13).
        "saved": f.money(max(tot["net"], ZERO), "saved"),
        "savings_rate": f.percent(pct(max(tot["net"], ZERO), tot["income"]), "savings rate"),
        **({"overspent": f.money(-tot["net"], "spent more than earned (spending above income)")}
           if tot["net"] < 0 else {}),
        "by_month": by_month,
        "note": ("Card bill payments are liabilities paid, not spending: card purchases are already counted. "
                 "Investments are not spending. When 'overspent' is present, spending was above income: say the "
                 "user spent that much more than they earned; never call it negative savings."),
        "source": _source(txns, ctx.store.statements(), "get_cash_flow"),
    }


def compare_periods(ctx: Ctx, month_a: str, month_b: str) -> dict:
    """Category change from month_a to month_b, new merchants, biggest movers."""
    months, _ = coverage_months(ctx.store)
    for m in (month_a, month_b):
        if m not in months:
            raise ValueError(f"no data for {m}; call list_data_coverage for available months")
    f = ctx.facts
    all_txns = ctx.txns()
    ta = [t for t in all_txns if _month_of(t.date) == month_a]
    tb = [t for t in all_txns if _month_of(t.date) == month_b]
    ca, cb = _category_totals(ta), _category_totals(tb)
    la, lb = month_display(month_a), month_display(month_b)
    rows = []
    for cat in sorted(set(ca) | set(cb)):
        a, b = ca.get(cat, ZERO), cb.get(cat, ZERO)
        rows.append((cat, a, b, b - a))
    rows.sort(key=lambda r: r[3], reverse=True)
    total_a, total_b = sum(ca.values(), ZERO), sum(cb.values(), ZERO)
    merchants_a = {t.merchant for t in ta if t.merchant and spend_amount(t) > 0}
    new_merchants: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for t in tb:
        if t.merchant and t.merchant not in merchants_a and spend_amount(t) > 0:
            new_merchants[t.merchant] += spend_amount(t)

    def cat_row(cat: str, a: Decimal, b: Decimal, d: Decimal) -> dict:
        row = {"category": cat, "month_a": f.money(a, f"{cat} {la}"), "month_b": f.money(b, f"{cat} {lb}"),
               "change": f.money(d, f"{cat} change {la} to {lb}")}
        if a > 0:
            row["change_pct"] = f.percent(pct(d, a), f"{cat} % change {la} to {lb}")
        return row

    f.month(month_a, "month_a")
    f.month(month_b, "month_b")
    return {
        "month_a": la, "month_b": lb,
        "total_a": f.money(total_a, f"total spend {la}"), "total_b": f.money(total_b, f"total spend {lb}"),
        "total_change": f.money(total_b - total_a, f"total spend change {la} to {lb}"),
        "total_change_pct": f.percent(pct(total_b - total_a, total_a), f"total spend % change {la} to {lb}"),
        "biggest_increases": [cat_row(*r) for r in rows if r[3] > 0][:3],
        "biggest_decreases": [cat_row(*r) for r in sorted(rows, key=lambda r: r[3]) if r[3] < 0][:3],
        "all_categories": [cat_row(*r) for r in rows],
        "new_merchants": [{"merchant": m, "amount": f.money(v, f"{m} spend {lb} (new)")}
                          for m, v in sorted(new_merchants.items(), key=lambda kv: kv[1], reverse=True)[:5]],
        "source": _source(ta + tb, ctx.store.statements(), "compare_periods"),
    }


def _detect_recurring(txns: list[Transaction]) -> list[dict]:
    groups: dict[str, list[Transaction]] = defaultdict(list)
    for t in txns:
        if t.kind == TxnKind.SPEND and t.direction == Direction.DEBIT:
            groups[t.merchant or t.description[:40]].append(t)
    found = []
    for name, items in groups.items():
        items.sort(key=lambda t: t.date)
        category = items[0].category
        if len(items) < 2 or category not in RECURRING_CATEGORIES:  # F18: gate by category
            continue
        amounts = [t.amount for t in items]
        last = amounts[-1]
        run = 1  # trailing charges at the latest price
        while run < len(amounts) and amounts[-run - 1] == last:
            run += 1
        before = amounts[:-run]
        previous_price = None
        if max(amounts) <= min(amounts) * Decimal("1.15"):  # amount stability
            if before and last > before[-1]:
                previous_price = before[-1]
        elif (before and max(before) <= min(before) * Decimal("1.15")
              and before[-1] < last <= median(before) * Decimal("1.6")):  # a price rise, not noise
            previous_price = before[-1]
        else:
            continue
        gaps = [(b.date - a.date).days for a, b in zip(items, items[1:])]
        med = median(gaps)
        if 25 <= med <= 35:
            freq, per_month = "monthly", Decimal(1)
        elif 80 <= med <= 100:
            freq, per_month = "quarterly", Decimal(1) / 3
        elif 350 <= med <= 380:
            freq, per_month = "yearly", Decimal(1) / 12
        else:
            continue
        latest = items[-1]
        found.append({"name": name, "category": category, "frequency": freq, "amount": latest.amount,
                      "monthly_cost": q2(latest.amount * per_month), "last_charged": latest.date,
                      "account_id": latest.account_id, "count": len(items), "txns": items,
                      "previous_price": previous_price, "first_charged": items[0].date})
    return sorted(found, key=lambda s: s["monthly_cost"], reverse=True)


def find_subscriptions(ctx: Ctx) -> dict:
    """Recurring payments with monthly cost and overlap groups (e.g. two video services)."""
    f = ctx.facts
    txns = ctx.txns()
    subs = _detect_recurring(txns)
    names = {s["name"] for s in subs}
    overlaps = []
    for group, members in OVERLAP_GROUPS.items():
        active = sorted(names & members)
        if len(active) >= 2:
            costs = {s["name"]: s["monthly_cost"] for s in subs if s["name"] in active}
            keep = max(costs, key=lambda n: costs[n])
            saving = sum(costs.values(), ZERO) - costs[keep]
            overlaps.append({
                "group": group, "services": active,
                "monthly_cost": f.money(sum(costs.values(), ZERO), f"{group} combined monthly cost"),
                "monthly_saving_if_keep_one": f.money(saving, f"{group} monthly saving keeping only {keep}"),
                "yearly_saving_if_keep_one": f.money(saving * 12, f"{group} yearly saving keeping only {keep}"),
            })
    total = sum((s["monthly_cost"] for s in subs), ZERO)
    used = [t for s in subs for t in s["txns"]]
    return {
        "subscriptions": [{
            "name": s["name"], "category": s["category"], "frequency": s["frequency"],
            "amount": f.money(s["amount"], f"{s['name']} charge"),
            "monthly_cost": f.money(s["monthly_cost"], f"{s['name']} monthly cost"),
            "last_charged": f.day(s["last_charged"], f"{s['name']} last charged"),
            "in_overlap": any(s["name"] in o["services"] for o in overlaps),
            "account_id": s["account_id"],
            **({"price_rise": {"from": f.money(s["previous_price"], f"{s['name']} previous price"),
                               "to": f.money(s["amount"], f"{s['name']} new price")}}
               if s["previous_price"] is not None else {}),
        } for s in subs],
        "total_monthly": f.money(total, "all recurring payments per month"),
        "total_yearly": f.money(total * 12, "all recurring payments per year"),
        "overlaps": overlaps,
        "source": _source(used, ctx.store.statements(), "find_subscriptions"),
    }


def get_transactions(ctx: Ctx, category: str | None = None, month: str | None = None,
                     merchant: str | None = None, account_id: str | None = None,
                     kind: str | None = None, limit: int = 20, search: str | None = None) -> dict:
    """Redacted rows behind a number (drill-down). limit <= 50."""
    limit = max(1, min(int(limit), TXN_CAP))
    f = ctx.facts
    rows = ctx.txns()
    if category:
        rows = [t for t in rows if t.category.lower() == category.lower()]
    if month:
        rows = [t for t in rows if _month_of(t.date) == month]
        f.note_months([month])
    if merchant:
        rows = [t for t in rows if t.merchant and merchant.lower() in t.merchant.lower()]
    if account_id:
        rows = [t for t in rows if t.account_id == account_id]
    if search:  # matches the REDACTED description, e.g. a token like [PERSON_3]
        rows = [t for t in rows if search.lower() in t.description.lower()]
    if kind:
        rows = [t for t in rows if str(t.kind) == kind]
    rows.sort(key=lambda t: (t.amount, t.date), reverse=True)
    shown = rows[:limit]
    return {
        "matched": f.count(len(rows), "matching transactions"),
        "total": f.money(sum((t.amount for t in rows), ZERO), "total of matching transactions"),
        "transactions": [{
            "id": t.id, "date": t.date.isoformat(), "account_id": t.account_id,
            "description": t.description, "merchant": t.merchant, "category": t.category,
            "kind": str(t.kind), "direction": str(t.direction),
            "amount": f.money(t.amount, f"{t.merchant or t.category} on {t.date.isoformat()}"),
            "ai_suggested": t.category_source == "ai_suggested",
        } for t in shown],
        "truncated": len(rows) > limit,
        "source": _source(shown, ctx.store.statements(), "get_transactions"),
    }


def get_portfolio_summary(ctx: Ctx) -> dict:
    """CAS holdings: value, invested, gain, allocation, monthly SIPs (Should)."""
    f = ctx.facts
    holdings = ctx.store.holdings()
    if not holdings:
        return {"loaded": False, "message": "No investment holdings loaded (CAS import is not set up yet)."}
    value = sum((h.value for h in holdings), ZERO)
    invested = sum((h.invested for h in holdings), ZERO)
    by_class: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for h in holdings:
        by_class[h.asset_class] += h.value
    classes = sorted(by_class.items(), key=lambda kv: kv[1], reverse=True)
    shares = largest_remainder_pcts([v for _, v in classes])
    sip_txns = [t for t in ctx.txns() if t.kind == TxnKind.INVESTMENT]
    months = {_month_of(t.date) for t in sip_txns}
    sip_avg = q2(sum((t.amount for t in sip_txns), ZERO) / len(months)) if months else ZERO
    return {
        "loaded": True,
        "current_value": f.money(value, "portfolio value"),
        "invested": f.money(invested, "amount invested"),
        "gain": f.money(value - invested, "unrealised gain"),
        "gain_pct": f.percent(pct(value - invested, invested), "unrealised gain %"),
        "allocation": [{"asset_class": c, "value": f.money(v, f"{c} value"), "share": f.percent(s, f"{c} share")}
                       for (c, v), s in zip(classes, shares)],
        "holdings": [{"scheme": h.scheme, "asset_class": h.asset_class, "value": f.money(h.value, f"{h.scheme} value"),
                      "gain": f.money(h.value - h.invested, f"{h.scheme} gain")} for h in holdings],
        "monthly_sip_average": f.money(sip_avg, "average monthly SIP from bank statements"),
        "note": "Only funds you already hold are named; this tool never recommends new ones.",
        "source": {"file_ids": [], "statement_periods": [], "txn_ids": [t.id for t in sip_txns][:TXN_CAP],
                   "truncated": len(sip_txns) > TXN_CAP, "computed_by": "get_portfolio_summary"},
    }


def project_savings(ctx: Ctx, monthly_amount: str | float | int, years: int = 10,
                    expected_return: str | float = "8") -> dict:
    """Deterministic monthly-SIP projection + affordability vs average net cash flow.
    expected_return is an annual percentage you assume, not a forecast."""
    f = ctx.facts
    p = Decimal(str(monthly_amount))
    years = int(years)
    if p <= 0 or not 1 <= years <= 50:
        raise ValueError("monthly_amount must be > 0 and years between 1 and 50")
    annual = Decimal(str(expected_return))
    if not Decimal("0") <= annual <= Decimal("30"):
        raise ValueError("expected_return must be between 0 and 30 (percent per year)")
    n = years * 12
    r = annual / 100 / 12
    fv = p * n if r == 0 else p * (((1 + r) ** n - 1) / r) * (1 + r)
    fv = q2(fv)
    invested = p * n
    months, complete = coverage_months(ctx.store)
    use = complete or months
    flow = _flow([t for t in ctx.txns() if _month_of(t.date) in use]) if use else None
    avg_net = q2(flow["net"] / len(use)) if flow and use else ZERO
    out = {
        "monthly_amount": f.money(p, "monthly investment"),
        "years": f.count(years, "years"),
        "assumed_annual_return": f.percent(annual, "assumed annual return"),
        "total_invested": f.money(invested, "total invested over the period"),
        "projected_value": f.money(fv, "projected value"),
        "projected_gain": f.money(fv - invested, "projected gain"),
        "average_monthly_surplus": f.money(avg_net, "average monthly net cash flow"),
        "share_of_surplus": f.percent(pct(p, avg_net) if avg_net > 0 else ZERO, "share of monthly surplus"),
        "affordable": bool(avg_net > 0 and p <= avg_net),
        "note": "Illustration with a fixed assumed return; real returns vary and can be negative.",
        "source": {"file_ids": [], "statement_periods": [], "txn_ids": [], "truncated": False,
                   "computed_by": "project_savings"},
    }
    return out


# ---------------------------------------------------------------- registry
@dataclass(frozen=True)
class ToolSpec:
    name: str
    fn: Callable[..., dict]
    description: str
    parameters: dict
    public: bool = True  # on the public MCP list


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


PERIOD_PARAM = {"type": "string", "description": "'all', 'latest', 'YYYY-MM', 'YYYY-MM:YYYY-MM' or 'last_N_months'"}

def category_pie(ctx: Ctx, period: str = "all", top: int = 6) -> dict:
    """Dashboard only (not an LLM/MCP tool): the top categories plus one "Other" slice, with shares that
    sum to exactly 100%. All sums done here in Decimal so the pie shows exact figures."""
    months = resolve_period(ctx.store, period)
    f = ctx.facts
    totals = _category_totals([t for t in ctx.txns() if _month_of(t.date) in months and spend_amount(t)])
    ordered = [(c, v) for c, v in sorted(totals.items(), key=lambda kv: kv[1], reverse=True) if v > 0]
    top = max(1, min(int(top), 12))
    slices = ordered[:top]
    rest = ordered[top:]
    if rest:
        slices.append(("Other", sum((v for _, v in rest), ZERO)))
    shares = largest_remainder_pcts([v for _, v in slices])
    return {
        "period": [month_display(m) for m in months],
        "total_spend": f.money(sum((v for _, v in ordered), ZERO), "total spend"),
        "slices": [{"category": c, "amount": f.money(v, f"{c} spend"), "share": f.percent(sh, f"{c} share of spend"),
                    "members": [m for m, _ in rest] if c == "Other" and rest else [c]}
                   for (c, v), sh in zip(slices, shares)],
    }


TOOLS: dict[str, ToolSpec] = {s.name: s for s in [
    ToolSpec("list_data_coverage", list_data_coverage,
             "Call first. Lists accounts and months with data, gaps, incomplete months and missing-card warnings.",
             _obj({})),
    ToolSpec("get_spend_summary", get_spend_summary,
             "Spending by category (sorted, with shares), top merchants and change vs previous month for one month.",
             _obj({"period": PERIOD_PARAM})),
    ToolSpec("get_cash_flow", get_cash_flow,
             "Income, spending, card bills paid (not spend), invested, net cash flow and savings rate, total and by month.",
             _obj({"period": PERIOD_PARAM})),
    ToolSpec("compare_periods", compare_periods,
             "Compare spending between two months: category changes, biggest movers and new merchants.",
             _obj({"month_a": {"type": "string", "description": "earlier month YYYY-MM"},
                   "month_b": {"type": "string", "description": "later month YYYY-MM"}}, ["month_a", "month_b"])),
    ToolSpec("find_subscriptions", find_subscriptions,
             "Recurring payments with monthly cost, plus overlapping services and what dropping duplicates saves.",
             _obj({})),
    ToolSpec("get_transactions", get_transactions,
             "Redacted transactions behind a number. Filter by category, month (YYYY-MM), merchant, account, kind "
             "or search (text in the redacted description, e.g. a person token like [PERSON_3]).",
             _obj({"category": {"type": "string"}, "month": {"type": "string"}, "merchant": {"type": "string"},
                   "account_id": {"type": "string"}, "kind": {"type": "string"}, "search": {"type": "string"},
                   "limit": {"type": "integer", "minimum": 1, "maximum": TXN_CAP}})),
    ToolSpec("get_portfolio_summary", get_portfolio_summary,
             "Investment holdings you already own: value, invested, gain, allocation and monthly SIPs.",
             _obj({})),
    ToolSpec("project_savings", project_savings,
             "Project a monthly investment over years at an assumed annual return, and check it against monthly surplus.",
             _obj({"monthly_amount": {"type": "number"}, "years": {"type": "integer"},
                   "expected_return": {"type": "number", "description": "assumed annual return in percent"}},
                  ["monthly_amount"])),
]}


def run_tool(name: str, store: Store, facts: FactSheet, args: dict | None = None) -> dict:
    spec = TOOLS.get(name)
    if spec is None:
        raise KeyError(f"unknown tool {name}")
    args = dict(args or {})
    currency = str(args.pop("currency", "") or "").upper() or None
    allowed = set(spec.parameters.get("properties", {}))
    clean = {k: v for k, v in args.items() if k in allowed and v is not None}
    ctx = Ctx(store.in_currency(currency), facts)
    out = spec.fn(ctx, **clean)
    if isinstance(out, dict):
        out.update(currency_meta(ctx.store))
    return out


def openai_tool_schemas(names: list[str] | None = None) -> list[dict]:
    return [{"type": "function", "function": {"name": s.name, "description": s.description, "parameters": s.parameters}}
            for s in TOOLS.values() if names is None or s.name in names]
