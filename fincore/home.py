"""Home screen "money check-up" (Dec 12 redesign, research/dashboard-metrics.md).

Answers "am I OK, and what should I do?" from statements only. Every figure is a fact
{id, value, display}, computed here in Decimal (the LLM never does this math):

1. headline        latest month: money left after spending, and spending vs your usual month
2. saved           kept tile: saved amount + savings rate for the latest month
3. fees            fees and interest you paid (late fees, GST on fees, finance charges, surcharges)
4. card_dues       per card, from its latest statement: total due, minimum due, due date, days left
5. subscriptions   recurring total, price rises, overlaps ("new" badge parked)
6. changes         top 3 category changes vs your usual month (median of up to 3 previous months)
7. cushion         savings balance / average monthly spending, in months (bar to 6)
8. cash_flow       money in vs money out per month

Skipped on purpose: safe-to-spend and net worth (not honest from historical PDFs).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from statistics import median

from fincore.facts import FactSheet, month_display
from fincore.models import AccountKind
from fincore.money import ZERO, pct, q2
from fincore.store import Store
from fincore.tools import (Ctx, currency_meta, _category_totals, _flow, _month_of, coverage_months, find_subscriptions,
                           spend_amount)

FEE_CATEGORY = "Fees & Charges"
CUSHION_TARGET_MONTHS = 6
USUAL_WINDOW = 3
BILLS_NOT_SUBSCRIPTIONS = {"Rent", "EMI & Loans", "Insurance"}  # recurring, but not "subscriptions"


def _usual(values: list[Decimal]) -> Decimal | None:
    return Decimal(str(median(values))) if values else None


def home_summary(store: Store, facts: FactSheet | None = None, today: date | None = None,
                 currency: str | None = None) -> dict:
    """One currency at a time (the one with most transactions unless asked): see Ctx / currency_meta."""
    f = facts or FactSheet()
    store = store.in_currency(currency)
    f.currency = store.currency
    meta = currency_meta(store)
    today = today or date.today()
    months, complete = coverage_months(store)
    if not months:
        return {"empty": True, **meta}
    latest = (complete or months)[-1]
    idx = months.index(latest)
    prior = months[max(0, idx - USUAL_WINDOW):idx]
    f.note_months(months)
    txns = store.transactions()
    by_month = {m: [t for t in txns if _month_of(t.date) == m] for m in months}
    flows = {m: _flow(by_month[m]) for m in months}
    label = month_display(latest)

    # 1-2. headline + saved tile
    cur = flows[latest]
    usual_spend = _usual([flows[m]["spend"] for m in prior])
    headline = {
        "month": f.month(latest),
        "left_after_spending": f.money(max(cur["income"] - cur["spend"], ZERO), f"money left after spending in {label}"),
        "spend": f.money(cur["spend"], f"spend {label}"),
        "income": f.money(cur["income"], f"income {label}"),
    }
    if usual_spend is not None:
        diff = q2(cur["spend"] - usual_spend)
        headline["vs_usual"] = f.money(abs(diff), f"spend in {label} {'above' if diff > 0 else 'below'} your usual month")
        headline["vs_usual_direction"] = "up" if diff > 0 else ("down" if diff < 0 else "same")
        headline["usual_spend"] = f.money(q2(usual_spend), "your usual monthly spend")
    if cur["net"] < 0:  # spending above income: no negative savings, say by how much (added 2026-12-13)
        headline["overspent"] = f.money(-cur["net"], f"spent more than earned in {label}")
    saved = {
        "saved": f.money(max(cur["net"], ZERO), f"saved in {label}"),
        "savings_rate": f.percent(pct(max(cur["net"], ZERO), cur["income"]), f"savings rate {label}"),
        "invested": f.money(cur["invested"], f"invested in {label}"),
        "spend": f.money(cur["spend"], f"spend {label}"),
        "income": f.money(cur["income"], f"income {label}"),
        **({"overspent": f.money(-cur["net"], f"spent more than earned in {label}")} if cur["net"] < 0 else {}),
    }

    # 3. fees and interest
    fee_txns = [t for t in txns if t.category == FEE_CATEGORY and spend_amount(t) > 0]
    fee_total = sum((spend_amount(t) for t in fee_txns), ZERO)
    fees = {
        "total": f.money(fee_total, f"fees and interest paid over {len(months)} months"),
        "months": f.count(len(months), "months covered"),
        "yearly_pace": f.money(q2(fee_total * 12 / len(months)), "fees and interest per year at this pace"),
        "items": [{"date": f.day(t.date, f"{t.merchant or 'fee'} date"), "name": t.merchant or t.description[:40],
                   "amount": f.money(t.amount, f"{t.merchant or 'fee'} on {t.date.isoformat()}")}
                  for t in sorted(fee_txns, key=lambda t: t.date, reverse=True)[:6]],
    }

    # 4. card dues (latest statement per card)
    latest_card: dict[str, dict] = {}
    for s in store.statements():
        if s["account_kind"] == str(AccountKind.CARD) and (
                s["account_id"] not in latest_card or s["period_end"] > latest_card[s["account_id"]]["period_end"]):
            latest_card[s["account_id"]] = s
    card_dues = []
    for acct, s in sorted(latest_card.items()):
        total_due = Decimal(s["closing"]) if s["closing"] else None
        if total_due is None:
            continue
        row: dict = {"account_id": acct, "institution": s["institution"],
                     "as_of": f.day(date.fromisoformat(s["period_end"]), f"{acct} statement date"),
                     "total_due": f.money(total_due, f"{acct} total due")}
        if s.get("min_due"):
            row["min_due"] = f.money(Decimal(s["min_due"]), f"{acct} minimum due")
        if s.get("due_date"):
            due = date.fromisoformat(s["due_date"])
            row["due_date"] = f.day(due, f"{acct} payment due date")
            row["days_left"] = f.count((due - today).days, f"days until {acct} is due")
            row["status"] = "overdue" if due < today else ("soon" if (due - today).days <= 7 else "ok")
        if s.get("credit_limit") and Decimal(s["credit_limit"]) > 0:
            row["utilisation"] = f.percent(pct(total_due, Decimal(s["credit_limit"])), f"{acct} credit used")
        card_dues.append(row)

    # 5. subscriptions (reuses the public tool; facts land in the same sheet)
    subs = find_subscriptions(Ctx(store, f))
    only = [s for s in subs["subscriptions"] if s["category"] not in BILLS_NOT_SUBSCRIPTIONS]
    sub_total = sum((Decimal(s["monthly_cost"]["value"]) for s in only), ZERO)
    subscriptions = {
        "count": f.count(len(only), "subscriptions"),
        "total_monthly": f.money(sub_total, "subscriptions per month"),
        "total_yearly": f.money(sub_total * 12, "subscriptions per year"),
        "price_rises": [{"name": s["name"], **s["price_rise"]} for s in only if "price_rise" in s],
        "overlaps": [{"group": o["group"], "services": o["services"], "yearly_saving": o["yearly_saving_if_keep_one"]}
                     for o in subs["overlaps"]],
        "top": [{"name": s["name"], "monthly_cost": s["monthly_cost"]} for s in only[:6]],
    }

    # 6. changes vs usual
    changes = []
    if prior:
        cur_cat = _category_totals(by_month[latest])
        prior_cat = [_category_totals(by_month[m]) for m in prior]
        deltas = []
        for cat in set(cur_cat) | {c for p in prior_cat for c in p}:
            usual = Decimal(str(median([p.get(cat, ZERO) for p in prior_cat])))
            delta = q2(cur_cat.get(cat, ZERO) - usual)
            if delta:
                deltas.append((cat, delta, usual))
        deltas.sort(key=lambda x: abs(x[1]), reverse=True)
        for cat, delta, usual in deltas[:3]:
            changes.append({"category": cat, "direction": "up" if delta > 0 else "down",
                            "change": f.money(abs(delta), f"{cat} {'above' if delta > 0 else 'below'} usual in {label}"),
                            "usual": f.money(q2(usual), f"{cat} usual month")})

    # 7. emergency cushion
    latest_sav: dict[str, dict] = {}
    for s in store.statements():
        if s["account_kind"] == str(AccountKind.SAVINGS) and s["closing"] and (
                s["account_id"] not in latest_sav or s["period_end"] > latest_sav[s["account_id"]]["period_end"]):
            latest_sav[s["account_id"]] = s
    balance = sum((Decimal(s["closing"]) for s in latest_sav.values()), ZERO)
    avg_spend = sum((flows[m]["spend"] for m in months), ZERO) / len(months)
    cushion = None
    if latest_sav and avg_spend > 0:
        cover = (balance / avg_spend).quantize(Decimal("0.1"))
        cushion = {"months": f.number(cover, "months of spending your savings cover", " months"),
                   "balance": f.money(balance, "savings balance (latest statements)"),
                   "avg_monthly_spend": f.money(q2(avg_spend), "average monthly spend"),
                   "target_months": CUSHION_TARGET_MONTHS}

    # 8. money in vs out
    cash_flow = [{"month": f.month(m), "in": f.money(flows[m]["income"], f"money in {month_display(m)}"),
                  "out": f.money(flows[m]["spend"], f"money out {month_display(m)}"),
                  "net": f.money(flows[m]["net"], f"net {month_display(m)}")} for m in months]

    return {"empty": False, "headline": headline, "saved": saved, "fees": fees, "card_dues": card_dues,
            "subscriptions": subscriptions, "changes": changes, "cushion": cushion, "cash_flow": cash_flow,
            "today": today.isoformat(), **meta}
