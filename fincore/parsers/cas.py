"""CAS (CAMS / KFintech consolidated account statement) via the casparser library.

SCAFFOLD ONLY (parked, status.md P3): detection and the mapping to `Holding`
are in place; it runs only if the optional `casparser` extra is installed and
Naman's CAS PDF is available. casparser does its own reconciliation (F4).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from fincore.money import ZERO, to_decimal


@dataclass
class Holding:
    scheme: str
    asset_class: str  # equity | debt | hybrid | other
    units: Decimal
    value: Decimal
    invested: Decimal
    sip_monthly: Decimal = ZERO


def looks_like_cas(text: str) -> bool:
    head = text[:3000].upper()
    return "CONSOLIDATED ACCOUNT STATEMENT" in head and ("CAMS" in head or "KFINTECH" in head or "KARVY" in head)


def _asset_class(name: str) -> str:
    n = name.lower()
    if any(k in n for k in ("liquid", "debt", "gilt", "bond", "money market", "overnight")):
        return "debt"
    if any(k in n for k in ("hybrid", "balanced", "asset allocation")):
        return "hybrid"
    if any(k in n for k in ("equity", "index", "nifty", "sensex", "flexi", "cap", "elss")):
        return "equity"
    return "other"


def parse_cas_pdf(path: str, password: str) -> list[Holding]:
    try:
        import casparser  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise RuntimeError("CAS parsing needs the optional 'cas' extra: pip install .[cas]") from exc
    data = casparser.read_cas_pdf(path, password)  # pragma: no cover - needs a real CAS
    return holdings_from_casparser(data if isinstance(data, dict) else data.model_dump())  # pragma: no cover


def holdings_from_casparser(data: dict) -> list[Holding]:
    """Map casparser's output dict to holdings (pure function, unit-tested)."""
    out: list[Holding] = []
    for folio in data.get("folios", []):
        for scheme in folio.get("schemes", []):
            valuation = scheme.get("valuation") or {}
            value = to_decimal(str(valuation.get("value", 0)))
            invested = to_decimal(str(valuation.get("cost", 0) or 0))
            name = scheme.get("scheme", "Unknown scheme")
            out.append(Holding(
                scheme=name, asset_class=_asset_class(name),
                units=to_decimal(str(scheme.get("close", 0))), value=value, invested=invested,
            ))
    return out
