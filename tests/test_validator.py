from decimal import Decimal

from fincore.facts import FactSheet
from fincore.validator import raw_facts_fallback, validate


def sheet():
    f = FactSheet()
    f.money(Decimal("8423.5"), "food")      # f1
    f.percent(Decimal("31.84"), "share")    # f2
    f.month("2026-10")                      # f3
    return f


def test_substitutes_exact_display():
    v = validate("Food was {f1} ({f2}) in October 2026.", sheet())
    assert v.ok and v.text == "Food was ₹8,423.50 (31.8%) in October 2026."
    assert v.used_facts == ["f1", "f2"]


def test_unknown_placeholder_fails():
    v = validate("Food was {f99}.", sheet())
    assert not v.ok and "f99" in v.errors[0]


def test_raw_numbers_fail_including_rounded_and_currency():
    for text in ("Food was 8,424.", "Food was ₹8.4k", "about 32% of spend", "Rs 500 more"):
        assert not validate(text, sheet()).ok, text


def test_allowed_numbers():
    f = sheet()
    assert validate("1. Food {f1}\n2. Share {f2}", f).ok            # list numbering
    assert validate("In 2026 food was {f1}.", f).ok                  # years
    assert validate("Card CARD_9012 had {f1}.", f).ok                # identifiers
    assert validate("On 5000 a month, {f1}.", f, "what if I save 5000 a month?").ok  # quoted from user


def test_month_outside_turn_periods_fails():
    assert not validate("In March 2026 food was {f1}.", sheet()).ok
    assert validate("There is no data for March.", sheet(), "what about March?").ok


def test_fallback_lists_facts():
    out = raw_facts_fallback(sheet())
    assert "food: ₹8,423.50" in out
