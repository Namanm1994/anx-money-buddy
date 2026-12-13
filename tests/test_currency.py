"""Each statement keeps its own currency; analytics never add different currencies together."""
from datetime import date
from decimal import Decimal

from fincore.facts import FactSheet
from fincore.home import home_summary
from fincore.money import format_money
from fincore.pipeline import ingest_text
from fincore.profile import Profile
from fincore.store import Store
from fincore.tools import run_tool
from test_european_banks import DB_CSV
from test_indian_banks import HDFC_SAV, ICICI_SAV


def _mixed() -> Store:
    store = Store()
    for i, text in enumerate([HDFC_SAV, ICICI_SAV, DB_CSV]):
        res = ingest_text(store, text, f"f{i}", Profile())
        assert res.status == "added", res.error
    return store


def test_format_money():
    assert format_money(Decimal("123456.5"), "INR") == "₹1,23,456.50"
    assert format_money(Decimal("-1234.5"), "EUR") == "-€1,234.50"
    assert format_money(Decimal("10"), "CHF") == "CHF 10.00"


def test_statements_and_accounts_carry_currency():
    store = _mixed()
    assert {s["account_id"]: s["currency"] for s in store.statements()}["SAV_3000"] == "EUR"
    assert store.currencies() == ["INR", "EUR"]


def test_default_view_is_primary_currency_with_a_note():
    store = _mixed()
    out = run_tool("get_cash_flow", store, FactSheet(), {"period": "all"})
    assert out["currency"]["code"] == "INR" and out["currencies"] == ["INR", "EUR"]
    assert "EUR" in out["currency_note"] and "never added together" in out["currency_note"]
    # the EUR salary (3,200) is not in the INR income
    assert "€" not in str(out) .replace(out["currency_note"], "")


def test_eur_view_formats_in_euro_and_excludes_inr():
    store = _mixed()
    out = run_tool("get_cash_flow", store, FactSheet(), {"period": "all", "currency": "eur"})
    assert out["currency"] == {"code": "EUR", "symbol": "€"}
    assert out["income"]["display"] == "€3,200.00", out["income"]
    assert "INR" in out["currency_note"]


def test_home_per_currency():
    store = _mixed()
    eur = home_summary(store, FactSheet(), date(2026, 7, 5), currency="EUR")
    assert eur["currency"]["code"] == "EUR" and eur["headline"]["income"]["display"].startswith("€")
    inr = home_summary(store, FactSheet(), date(2026, 7, 5))
    assert inr["currency"]["code"] == "INR" and inr["headline"]["income"]["display"].startswith("₹")


def test_single_currency_has_no_note():
    store = Store()
    ingest_text(store, HDFC_SAV, "f", Profile())
    out = run_tool("get_spend_summary", store, FactSheet(), {"period": "all"})
    assert "currency_note" not in out and out["currency"]["code"] == "INR"


# ---- currency read from the document, bank default as fallback ----
from fincore.parsers import parse_text  # noqa: E402
from fincore.parsers.currency import detect_currency  # noqa: E402
from test_european_banks import DE_PDF_TEXT, REVOLUT_CSV  # noqa: E402
from test_indian_banks import HDFC_CARD, ICICI_CARD  # noqa: E402


def test_detect_currency_signals():
    assert detect_currency("Date Transaction Description Amount (in Rs.)") == "INR"
    assert detect_currency("Betrag (EUR) 12,50 € 3,00 €") == "EUR"
    assert detect_currency("one foreign charge USD 72.00") is None  # too weak to override anything


def test_indian_card_with_one_foreign_charge_stays_inr_without_warning():
    st = parse_text(ICICI_CARD, "f")
    assert st.currency == "INR" and not any("currency" in w.lower() or "shows amounts" in w for w in st.warnings)
    assert parse_text(HDFC_CARD, "f").currency == "INR"


def test_document_currency_overrides_bank_default_and_warns():
    usd = DE_PDF_TEXT.replace("Buchung Valuta Vorgang Soll Haben", "Buchung Valuta Vorgang Betrag (USD)")
    st = parse_text(usd, "f")
    assert st.currency == "USD" and st.currency_source == "document"
    assert any("shows amounts in USD" in w and "EUR" in w for w in st.warnings)


def test_currency_field_wins_over_text_but_mismatch_is_flagged():
    gbp = REVOLUT_CSV.replace(",EUR,", ",GBP,")
    st = parse_text(gbp, "f")
    assert st.currency == "GBP" and not st.warnings or all("currency field" not in w for w in st.warnings)
    mixed = gbp + "\n" + "Note: amounts (EUR) " + "€ " * 10 + "\n"
    st2 = parse_text(mixed, "f")
    assert st2.currency == "GBP" and any("currency field says GBP" in w for w in st2.warnings)
