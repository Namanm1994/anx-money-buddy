"""Home "money check-up" (Dec 12 redesign): statement-only metrics, exact facts."""
from datetime import date
from decimal import Decimal

from fincore.facts import FactSheet
from fincore.home import home_summary
from fincore.parsers import parse_text
from fincore.sample_data import generate
from fincore.serialize import statement_from_dict, statement_to_dict
from fincore.store import Store

TODAY = date(2026, 12, 12)


def test_card_statement_fields_parse_and_survive_the_sandbox_round_trip():
    card_text = next(t for n, t in generate() if n.startswith("card_") and "2026-11" in n)
    st = parse_text(card_text, "f")
    assert st.due_date == date(2026, 12, 18) and st.credit_limit == Decimal("200000.00") and st.min_due > 0
    back = statement_from_dict(statement_to_dict(st), "f")
    assert (back.due_date, back.min_due, back.credit_limit) == (st.due_date, st.min_due, st.credit_limit)


def test_card_dues_days_left_and_status(sample_store):
    h = home_summary(sample_store, FactSheet(), TODAY)
    card = h["card_dues"][0]
    assert card["account_id"] == "CARD_9012" and card["due_date"]["value"] == "2026-12-18"
    assert card["days_left"]["value"] == "6" and card["status"] == "soon"
    assert home_summary(sample_store, FactSheet(), date(2026, 12, 20))["card_dues"][0]["status"] == "overdue"


def test_fees_headline_cushion_and_changes(sample_store):
    h = home_summary(sample_store, FactSheet(), TODAY)
    assert Decimal(h["fees"]["total"]["value"]) == Decimal("910.00")  # late fee + GST + fuel surcharge
    assert h["headline"]["month"]["value"] == "2026-11"
    left = Decimal(h["headline"]["left_after_spending"]["value"])
    assert left == Decimal(h["headline"]["income"]["value"]) - Decimal(h["headline"]["spend"]["value"])
    assert h["headline"]["vs_usual_direction"] in ("up", "down", "same")
    assert Decimal(h["cushion"]["months"]["value"]) > 0 and h["cushion"]["target_months"] == 6
    assert 1 <= len(h["changes"]) <= 3


def test_subscriptions_exclude_rent_and_flag_price_rises(sample_store):
    subs = home_summary(sample_store, FactSheet(), TODAY)["subscriptions"]
    names = [s["name"] for s in subs["top"]]
    assert "Rent" not in names and "LIC" not in names
    assert any(p["name"] == "Spotify" and p["from"]["value"] == "119.00" and p["to"]["value"] == "139.00"
               for p in subs["price_rises"])
    assert subs["overlaps"]


def test_empty_store():
    assert home_summary(Store(), FactSheet(), TODAY)["empty"] is True


def test_checkup_is_app_only_tool(settings, sample_store):
    import asyncio
    from fastmcp import Client
    from fincore.sample_data import SAMPLE_PROFILE
    from fincore.server.mcp_server import build_mcp
    from fincore.server.sessions import Session
    sess = Session("t", sample_store, SAMPLE_PROFILE)

    async def names(**kw):
        async with Client(build_mcp(settings, lambda: sess, **kw)) as c:
            return {t.name for t in await c.list_tools()}
    assert "get_money_checkup" not in asyncio.run(names())
    assert "get_money_checkup" in asyncio.run(names(facts_provider=lambda: FactSheet(), internal=True))


def test_overspent_month_shows_how_much_not_negative_savings(store):
    """Spending above income: no negative 'saved'; an 'overspent' figure instead (2026-12-13)."""
    from datetime import date
    from decimal import Decimal as D
    from fincore.models import AccountKind, Direction, Statement, Transaction
    from fincore.pipeline import ingest_statement
    from fincore.profile import Profile
    txns = [Transaction("SAV_1", AccountKind.SAVINGS, date(2026, 6, 2), "NEFT-ACME-SALARY", D("50000"), Direction.CREDIT, "f"),
            Transaction("SAV_1", AccountKind.SAVINGS, date(2026, 6, 5), "POS 1234 CROMA", D("70000"), Direction.DEBIT, "f"),
            Transaction("SAV_1", AccountKind.SAVINGS, date(2026, 6, 9), "UPI/412345678901/UPSTOX/upstox@icici/", D("10000"),
                        Direction.DEBIT, "f")]
    st = Statement(file_id="f", account_id="SAV_1", account_kind=AccountKind.SAVINGS, institution="Demo Bank",
                   period_start=date(2026, 6, 1), period_end=date(2026, 6, 30), opening_balance=D("100000"),
                   closing_balance=D("70000"), transactions=txns)
    ingest_statement(store, st, Profile())
    h = home_summary(store, FactSheet(), date(2026, 7, 15))
    assert D(h["saved"]["saved"]["value"]) == 0 and D(h["saved"]["overspent"]["value"]) == D("20000")
    assert D(h["saved"]["invested"]["value"]) == D("10000")  # investment is not spending
    assert D(h["headline"]["overspent"]["value"]) == D("20000") and D(h["headline"]["left_after_spending"]["value"]) == 0
    assert not h["saved"]["savings_rate"]["display"].startswith("-")
