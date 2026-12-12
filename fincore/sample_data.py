"""Deterministic synthetic dataset (P8 stub until Naman's dataset decisions land).

Fictional person, 6 months (Jun-Nov 2026), one savings account and one card,
with planted problems the demo should find:
  - overlapping video subscriptions (Netflix + Prime + Hotstar) and music
  - food delivery jumping in October (video Q3: "why did spending jump?")
  - card late fee + GST in September
  - card bill payments to a second card with no statements (F5 warning)
  - counterparty names in UPI strings (landlord, friend: F7 / N3 leak test)
  - matched refund, unmatched cashback (F20), a reversal pair, SIPs
Everything here is invented; names, numbers and IDs are not real.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from fincore.money import ZERO
from fincore.parsers.cas import Holding
from fincore.profile import Profile

SAMPLE_PROFILE = Profile(names=["Asha Verma"], pan="ABCPV1234K", phones=["9876501234"],
                         emails=["asha.verma@example.com"])

# Planted PII the leak test asserts never reaches stored data, tools or LLM prompts.
PLANTED_PII = ["Asha Verma", "Verma", "ABCPV1234K", "9876501234", "asha.verma@example.com",
               "RAKESH IYER", "NEHA KULKARNI", "rakesh.iyer@okhdfcbank", "neha.k@oksbi",
               "50100234567890", "4012888888881881", "HDFC0001234"]

MONTHS = ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]


@dataclass
class Row:
    d: date
    desc: str
    debit: Decimal = ZERO
    credit: Decimal = ZERO


def _fmt(v: Decimal) -> str:
    return f"{v:,.2f}" if v else ""


def _render(kind: str, account: str, start: date, end: date, opening: Decimal, rows: list[Row],
            institution: str) -> tuple[str, Decimal]:
    rows = sorted(rows, key=lambda r: r.d)
    if kind == "SAVINGS":
        closing = opening + sum((r.credit for r in rows), ZERO) - sum((r.debit for r in rows), ZERO)
    else:
        closing = opening + sum((r.debit for r in rows), ZERO) - sum((r.credit for r in rows), ZERO)
    lines = [
        "SYNTHETIC STATEMENT v1",
        f"INSTITUTION: {institution}",
        f"ACCOUNT TYPE: {kind}",
        f"ACCOUNT: {account}",
        "HOLDER: ASHA VERMA",
        f"PERIOD: {start.isoformat()} TO {end.isoformat()}",
        f"OPENING BALANCE: {opening:,.2f}",
        f"CLOSING BALANCE: {closing:,.2f}",
    ]
    if kind == "CARD":
        lines += [f"PAYMENT DUE DATE: {(end + timedelta(days=18)).isoformat()}",
                  f"MINIMUM AMOUNT DUE: {max(ZERO, (closing * Decimal('0.05')).quantize(Decimal('0.01'))):,.2f}",
                  "CREDIT LIMIT: 200,000.00"]
    lines += [
        "TXN | DATE | DESCRIPTION | DEBIT | CREDIT",
    ]
    lines += [f"TXN | {r.d.isoformat()} | {r.desc} | {_fmt(r.debit)} | {_fmt(r.credit)}" for r in rows]
    return "\n".join(lines) + "\n", closing


def _month_bounds(ym: str) -> tuple[date, date]:
    y, m = map(int, ym.split("-"))
    start = date(y, m, 1)
    end = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
    return start, end


def generate() -> list[tuple[str, str]]:
    """Return [(filename, statement_text)] for every month and account."""
    rng = random.Random(48)
    files: list[tuple[str, str]] = []
    sav_bal = Decimal("142350.00")
    card_due = Decimal("0.00")
    ref = 612300000000
    for i, ym in enumerate(MONTHS):
        start, end = _month_bounds(ym)
        d = lambda day: date(start.year, start.month, min(day, end.day))  # noqa: E731
        ref += 7919

        def upi(payee: str, vpa: str, note: str = "Payment") -> str:
            nonlocal ref
            ref += 131
            return f"UPI/{ref}/{payee}/{vpa}/{note}"

        # ---------------- card (charges in month; bill for it paid next month) ----------------
        card: list[Row] = [
            Row(d(3), "NETFLIX.COM MUMBAI", Decimal("649.00")),
            Row(d(6), "AMAZON PRIME MEMBERSHIP", Decimal("299.00")),
            Row(d(9), "DISNEY HOTSTAR SUBSCRIPTION", Decimal("299.00")),
            Row(d(11), "AMAZON PAY INDIA SHOPPING", Decimal(rng.randrange(1500, 4500))),
            Row(d(18), "FLIPKART INTERNET", Decimal(rng.randrange(800, 3000))),
            Row(d(21), "UBER INDIA TRIP", Decimal(rng.randrange(250, 700))),
            Row(d(24), "HPCL FUEL STATION", Decimal("2500.00")),
            Row(d(26), "BOOKMYSHOW", Decimal(rng.randrange(400, 1200))),
        ]
        food_orders = 9 if ym != "2026-10" else 24  # planted October jump
        for k in range(food_orders):
            vendor = "SWIGGY BANGALORE" if k % 2 == 0 else "ZOMATO ORDER"
            card.append(Row(d(1 + (k * 29) // food_orders), vendor, Decimal(rng.randrange(280, 760))))
        if ym == "2026-10":  # festive shopping on top of the delivery jump
            card.append(Row(d(20), "MYNTRA DESIGNS FESTIVE SALE", Decimal("6890.00")))
        if ym == "2026-09":
            card += [Row(d(5), "LATE PAYMENT FEE", Decimal("750.00")),
                     Row(d(5), "IGST ON LATE PAYMENT FEE", Decimal("135.00"))]
        if ym == "2026-08":
            card.append(Row(d(27), "REFUND AMAZON PAY INDIA SHOPPING", ZERO, Decimal("1200.00")))
        if ym == "2026-07":
            card.append(Row(d(28), "CASHBACK CREDIT", ZERO, Decimal("150.00")))
        if ym == "2026-11":
            card.append(Row(d(15), "FUEL SURCHARGE CARD 4012888888881881", Decimal("25.00")))
        if card_due > 0:
            card.append(Row(d(12), "PAYMENT RECEIVED - THANK YOU", ZERO, card_due))
        text, new_due = _render("CARD", "XXXXXXXXXXXX9012", start, end, card_due, card, "Demo Card Co")
        files.append((f"card_9012_{ym}.txt", text))
        paid_this_month = card_due
        card_due = new_due

        # ---------------- savings ----------------
        sav: list[Row] = [
            Row(d(1), "NEFT-ACME TECHNOLOGIES PVT LTD-SALARY", ZERO, Decimal("125000.00")),
            Row(d(2), upi("RAKESH IYER", "rakesh.iyer@okhdfcbank", "RENT"), Decimal("38000.00")),
            Row(d(4), upi("SPOTIFY", "spotify@ybl"), Decimal("139.00" if ym == "2026-11" else "119.00")),  # price rise
            Row(d(5), upi("YOUTUBE PREMIUM", "youtube@okicici"), Decimal("149.00")),
            Row(d(7), "NACH-MF-SIP NIFTY INDEX FUND", Decimal("15000.00")),
            Row(d(8), upi("AIRTEL", "airtel@paytm", "Broadband"), Decimal("999.00")),
            Row(d(10), upi("BESCOM", "bescom@ybl", "Electricity"), Decimal(rng.randrange(1400, 2600))),
            Row(d(14), upi("BIGBASKET", "bigbasket@icici"), Decimal(rng.randrange(3000, 5200))),
            Row(d(19), upi("BLINKIT", "blinkit@axl"), Decimal(rng.randrange(900, 2100))),
            Row(d(22), upi("CULTFIT", "cultfit@ybl"), Decimal("1499.00")),
            Row(d(25), "ATM WDL CASH WITHDRAWAL", Decimal("3000.00")),
            Row(d(28), "LIC PREMIUM", Decimal("2400.00")) if ym in ("2026-06", "2026-09") else None,
            Row(d(29), "INTEREST CREDIT", ZERO, Decimal(rng.randrange(380, 520))) if ym in ("2026-06", "2026-09") else None,
            Row(d(20), upi("NEHA KULKARNI", "neha.k@oksbi", "Dinner split"), Decimal(rng.randrange(600, 1800))),
        ]
        if paid_this_month > 0:
            sav.append(Row(d(12), "CC PAYMENT XXXXXXXXXXXX9012 CARD BILL PAYMENT", paid_this_month))
        # planted F5: payments to a card whose statements are not loaded
        sav.append(Row(d(16), "CC PAYMENT XXXXXXXXXXXX7788 CARD BILL PAYMENT", Decimal(rng.randrange(4000, 9000))))
        if ym == "2026-08":
            sav.append(Row(d(17), upi("ZEPTO", "zepto@ybl"), Decimal("845.00")))
            sav.append(Row(d(18), "REVERSAL UPI ZEPTO", ZERO, Decimal("845.00")))
        if ym == "2026-07":
            sav.append(Row(d(15), "NEFT-HDFC0001234-50100234567890-NEHA KULKARNI-TRIP SHARE", ZERO, Decimal("4200.00")))
        if i == 2:
            sav.append(Row(d(23), "IMPS-RAKESH IYER-SECURITY DEPOSIT TOP UP", Decimal("5000.00")))
        sav = [r for r in sav if r is not None]
        text, sav_bal = _render("SAVINGS", "XXXXXXXX4821", start, end, sav_bal, sav, "Demo Bank")
        files.append((f"savings_4821_{ym}.txt", text))
    return files


def sample_holdings() -> list[Holding]:
    return [
        Holding("Demo Nifty 50 Index Fund - Direct Growth", "equity", Decimal("1520.330"), Decimal("312450.00"),
                Decimal("265000.00"), Decimal("15000.00")),
        Holding("Demo Flexi Cap Fund - Direct Growth", "equity", Decimal("870.120"), Decimal("148900.00"),
                Decimal("130000.00")),
        Holding("Demo Liquid Fund - Direct Growth", "debt", Decimal("42.500"), Decimal("120300.00"),
                Decimal("115000.00")),
    ]


def load_sample(store) -> list[dict]:
    """Ingest the synthetic dataset into a store. Returns per-file summaries."""
    from fincore.models import make_file_id
    from fincore.pipeline import ingest_text

    results = []
    for name, text in generate():
        res = ingest_text(store, text, make_file_id(text.encode()), SAMPLE_PROFILE, source="sample")
        results.append(res.to_dict() | {"name": name})
    store.set_holdings(sample_holdings())
    return results
