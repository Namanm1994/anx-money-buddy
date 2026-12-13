"""Decimal money helpers. No floats touch amounts anywhere in the core."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ZERO = Decimal("0")
PAISE = Decimal("0.01")


def to_decimal(raw: str | int | Decimal | None) -> Decimal:
    """Parse '1,23,456.50', '₹ 99.00', '(120.00)', 'Rs.5' into a Decimal."""
    if raw is None:
        return ZERO
    if isinstance(raw, Decimal):
        return raw
    if isinstance(raw, int):
        return Decimal(raw)
    text = str(raw).strip()
    if not text:
        return ZERO
    negative = text.startswith("(") and text.endswith(")") or text.startswith("-")
    cleaned = (
        text.replace("₹", "").replace("Rs.", "").replace("Rs", "").replace("INR", "")
        .replace(",", "").replace("(", "").replace(")", "").replace("-", "").strip()
    )
    if cleaned.upper().endswith(("CR", "DR")):
        cleaned = cleaned[:-2].strip()
    try:
        value = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError(f"not an amount: {raw!r}") from exc
    return -value if negative else value


def q2(value: Decimal) -> Decimal:
    return value.quantize(PAISE, rounding=ROUND_HALF_UP)


def _group_indian(integer_digits: str) -> str:
    """12345678 -> 1,23,45,678 (lakh/crore grouping)."""
    if len(integer_digits) <= 3:
        return integer_digits
    head, tail = integer_digits[:-3], integer_digits[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


def format_inr(value: Decimal, *, decimals: bool = True) -> str:
    """Decimal('123456.5') -> '₹1,23,456.50'. Negative -> '-₹…'."""
    v = q2(value) if decimals else value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    sign = "-" if v < 0 else ""
    v = abs(v)
    text = f"{v:.2f}" if decimals else f"{v:.0f}"
    if decimals:
        integer, frac = text.split(".")
        return f"{sign}₹{_group_indian(integer)}.{frac}"
    return f"{sign}₹{_group_indian(text)}"


def format_pct(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%"


def pct(part: Decimal, whole: Decimal) -> Decimal:
    if whole == 0:
        return ZERO
    return (part * 100 / whole).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def largest_remainder_pcts(values: list[Decimal]) -> list[Decimal]:
    """Percent shares (1 decimal) that always sum to exactly 100.0."""
    total = sum(values, ZERO)
    if total <= 0:
        return [ZERO for _ in values]
    raw = [v * 1000 / total for v in values]  # tenths of a percent
    floors = [int(r) for r in raw]
    short = 1000 - sum(floors)
    order = sorted(range(len(values)), key=lambda i: raw[i] - floors[i], reverse=True)
    for i in order[:short]:
        floors[i] += 1
    return [Decimal(f) / 10 for f in floors]


CURRENCY_SYMBOLS = {"INR": "₹", "EUR": "€", "GBP": "£", "USD": "$", "CHF": "CHF ", "PLN": "zł ", "SEK": "kr ",
                    "DKK": "kr ", "NOK": "kr ", "CZK": "Kč ", "HUF": "Ft "}


def currency_symbol(code: str) -> str:
    code = (code or "INR").upper()
    return CURRENCY_SYMBOLS.get(code, f"{code} ")


def format_money(value: Decimal, currency: str = "INR", *, decimals: bool = True) -> str:
    """INR keeps lakh/crore grouping (₹1,23,456.50); others use thousands grouping (€1,234.56)."""
    if (currency or "INR").upper() == "INR":
        return format_inr(value, decimals=decimals)
    v = q2(value) if decimals else value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    sign = "-" if v < 0 else ""
    body = f"{abs(v):,.2f}" if decimals else f"{abs(v):,.0f}"
    return f"{sign}{currency_symbol(currency)}{body}"
