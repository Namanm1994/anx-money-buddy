from decimal import Decimal

import pytest

from fincore.money import format_inr, format_pct, largest_remainder_pcts, to_decimal


@pytest.mark.parametrize("raw,expected", [
    ("1,23,456.50", "123456.50"), ("₹ 99.00", "99.00"), ("(120.00)", "-120.00"), ("Rs.5", "5"),
    ("", "0"), ("1,000.00 CR", "1000.00"),
])
def test_to_decimal(raw, expected):
    assert to_decimal(raw) == Decimal(expected)


def test_to_decimal_rejects_text():
    with pytest.raises(ValueError):
        to_decimal("DEBIT")


@pytest.mark.parametrize("v,expected", [
    ("0", "₹0.00"), ("999", "₹999.00"), ("1000", "₹1,000.00"), ("123456.5", "₹1,23,456.50"),
    ("12345678.9", "₹1,23,45,678.90"), ("-8423.5", "-₹8,423.50"),
])
def test_format_inr_indian_grouping(v, expected):
    assert format_inr(Decimal(v)) == expected


def test_format_pct():
    assert format_pct(Decimal("31.84")) == "31.8%"


def test_largest_remainder_sums_to_100():
    shares = largest_remainder_pcts([Decimal(1), Decimal(1), Decimal(1)])
    assert sum(shares) == Decimal(100)
    assert largest_remainder_pcts([]) == []
