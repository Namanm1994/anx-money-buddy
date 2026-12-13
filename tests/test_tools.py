from decimal import Decimal

import pytest

from fincore.facts import FactSheet
from fincore.tools import TOOLS, openai_tool_schemas, run_tool


def call(store, name, **args):
    return run_tool(name, store, FactSheet(), args)


def D(fact):
    return Decimal(fact["value"])


def test_every_number_is_a_fact(sample_store):
    out = call(sample_store, "get_cash_flow")
    for key in ("income", "spend", "liabilities_paid", "net_cash_flow", "savings_rate"):
        assert set(out[key]) == {"id", "value", "display"}


def test_card_bills_not_in_spend_and_flow_adds_up(sample_store):
    cf = call(sample_store, "get_cash_flow")
    assert D(cf["liabilities_paid"]) > 0
    assert D(cf["net_cash_flow"]) == D(cf["income"]) - D(cf["spend"])
    spend = call(sample_store, "get_spend_summary")
    assert D(spend["total_spend"]) == D(cf["spend"])
    assert sum(D(c["amount"]) for c in spend["categories"]) == D(spend["total_spend"])
    assert sum(D(c["share"]) for c in spend["categories"]) == Decimal("100.0")
    monthly = sum(D(m["spend"]) for m in cf["by_month"])
    assert monthly == D(cf["spend"])


def test_coverage_reports_missing_card(sample_store):
    cov = call(sample_store, "list_data_coverage")
    assert len(cov["months"]) == 6 and not cov["incomplete_months"]
    assert any("CARD_7788" in w for w in cov["warnings"])


def test_compare_finds_october_jump(sample_store):
    out = call(sample_store, "compare_periods", month_a="2026-09", month_b="2026-10")
    cats = [r["category"] for r in out["biggest_increases"]]
    assert "Food & Dining" in cats and "Shopping" in cats
    assert D(out["total_change"]) == D(out["total_b"]) - D(out["total_a"])
    assert any(m["merchant"] == "Myntra" for m in out["new_merchants"])


def test_compare_rejects_unknown_month(sample_store):
    with pytest.raises(ValueError):
        call(sample_store, "compare_periods", month_a="2025-01", month_b="2026-10")


def test_subscriptions_and_overlaps(sample_store):
    out = call(sample_store, "find_subscriptions")
    names = {s["name"] for s in out["subscriptions"]}
    assert {"Netflix", "Amazon Prime", "Disney+ Hotstar", "Spotify"} <= names
    assert "Swiggy" not in names and "Zomato" not in names  # habits are not subscriptions (F18)
    video = next(o for o in out["overlaps"] if o["group"] == "Video streaming")
    assert D(video["yearly_saving_if_keep_one"]) == D(video["monthly_saving_if_keep_one"]) * 12
    lic = next(s for s in out["subscriptions"] if s["name"] == "LIC")
    assert lic["frequency"] == "quarterly"


def test_transactions_limit_capped(sample_store):
    out = call(sample_store, "get_transactions", limit=500)
    assert len(out["transactions"]) == 50 and out["truncated"]
    assert int(out["matched"]["value"]) > 50


def test_period_parsing(sample_store):
    out = call(sample_store, "get_spend_summary", period="2026-10")
    assert out["period"] == ["October 2026"] and out["previous_month"] == "September 2026"
    assert call(sample_store, "get_cash_flow", period="last_3_months")["period"][0] == "September 2026"
    with pytest.raises(ValueError):
        call(sample_store, "get_cash_flow", period="yesterday")


def test_project_savings_math(sample_store):
    out = call(sample_store, "project_savings", monthly_amount=10000, years=10, expected_return=0)
    assert D(out["projected_value"]) == Decimal("1200000")
    out = call(sample_store, "project_savings", monthly_amount=10000, years=10, expected_return=12)
    assert Decimal("2300000") < D(out["projected_value"]) < Decimal("2340000")
    with pytest.raises(ValueError):
        call(sample_store, "project_savings", monthly_amount=-5)


def test_portfolio(sample_store):
    out = call(sample_store, "get_portfolio_summary")
    assert out["loaded"] and D(out["gain"]) == D(out["current_value"]) - D(out["invested"])
    assert sum(D(a["share"]) for a in out["allocation"]) == Decimal("100.0")


def test_empty_store_is_safe(store):
    assert call(store, "get_cash_flow")["period"] == []
    assert call(store, "find_subscriptions")["subscriptions"] == []
    assert call(store, "get_portfolio_summary")["loaded"] is False


def test_unknown_args_are_dropped(sample_store):
    call(sample_store, "list_data_coverage", sql="DROP TABLE")


def test_schemas():
    names = [s["function"]["name"] for s in openai_tool_schemas()]
    assert len(names) <= 8 and "generate_savings_report" not in names
    assert all(TOOLS[n].description for n in names)


def test_category_pie_groups_rest_into_other_and_sums_to_100(sample_store):
    from decimal import Decimal
    from fincore.facts import FactSheet
    from fincore.tools import Ctx, category_pie, get_spend_summary
    pie = category_pie(Ctx(sample_store, FactSheet()), "all", 3)
    cats = [s["category"] for s in pie["slices"]]
    assert len(cats) == 4 and cats[-1] == "Other" and pie["slices"][-1]["members"]
    assert sum(Decimal(s["share"]["value"]) for s in pie["slices"]) == Decimal("100")
    total = sum(Decimal(s["amount"]["value"]) for s in pie["slices"])
    assert total == Decimal(pie["total_spend"]["value"])
    full = get_spend_summary(Ctx(sample_store, FactSheet()), "all")
    assert [c["category"] for c in full["categories"][:3]] == cats[:3]


def test_category_pie_is_not_an_llm_tool():
    from fincore.tools import TOOLS
    assert "category_pie" not in TOOLS


def test_cash_flow_reports_overspent_not_negative_savings(store):
    from datetime import date
    from decimal import Decimal as D
    from fincore.facts import FactSheet
    from fincore.models import AccountKind, Direction, Statement, Transaction
    from fincore.pipeline import ingest_statement
    from fincore.profile import Profile
    from fincore.tools import run_tool
    txns = [Transaction("SAV_1", AccountKind.SAVINGS, date(2026, 6, 2), "NEFT-ACME-SALARY", D("50000"), Direction.CREDIT, "f"),
            Transaction("SAV_1", AccountKind.SAVINGS, date(2026, 6, 5), "POS 1234 CROMA", D("70000"), Direction.DEBIT, "f")]
    ingest_statement(store, Statement(file_id="f", account_id="SAV_1", account_kind=AccountKind.SAVINGS,
                                      institution="Demo Bank", period_start=date(2026, 6, 1), period_end=date(2026, 6, 30),
                                      opening_balance=D("100000"), closing_balance=D("80000"), transactions=txns), Profile())
    out = run_tool("get_cash_flow", store, FactSheet(), {})
    assert D(out["saved"]["value"]) == 0 and D(out["overspent"]["value"]) == D("20000")
    assert D(out["net_cash_flow"]["value"]) == D("-20000")  # kept as data; the words come from 'overspent'
    assert "overspent" in out["by_month"][0]
