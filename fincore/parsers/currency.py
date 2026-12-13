"""Which currency a statement is in, read from the document itself (symbols, ISO codes, column headers).

Bank parsers start from the bank's usual currency (INR for Indian banks, EUR for European ones).
After parsing, `apply_document_currency` looks at the text:
* a clear signal in the document (e.g. "Amount (in Rs.)", "Betrag (EUR)", many "€"/"₹" amounts) wins over
  the bank default, with a warning saying both;
* if the parser read the currency from a structured field (CSV currency column, CAMT Ccy, MT940 balance),
  that field wins and a disagreeing document text only adds a warning;
* weak or mixed signals (a card statement with one "USD 72.00" foreign charge) change nothing.
"""
from __future__ import annotations

import re
from collections import Counter

from fincore.models import Statement

# (currency, pattern, weight). Column-header forms are strong; loose mentions weak.
_SIGNALS: list[tuple[str, re.Pattern[str], int]] = [
    ("INR", re.compile(r"\((?:in\s*)?(?:Rs\.?|INR|₹)\s*\)", re.I), 3),
    ("INR", re.compile(r"₹"), 1),
    ("INR", re.compile(r"\bINR\b"), 1),
    ("INR", re.compile(r"\bRs\.?\s?\d"), 1),
    ("EUR", re.compile(r"\((?:in\s*)?(?:EUR|€)\s*\)", re.I), 3),
    ("EUR", re.compile(r"€"), 1),
    ("EUR", re.compile(r"\bEUR\b"), 1),
    ("USD", re.compile(r"\((?:in\s*)?(?:USD|US\$|\$)\s*\)", re.I), 3),
    ("USD", re.compile(r"\bUSD\b|US\$"), 1),
    ("USD", re.compile(r"(?<![A-Z])\$\s?\d"), 1),
    ("GBP", re.compile(r"\((?:in\s*)?(?:GBP|£)\s*\)", re.I), 3),
    ("GBP", re.compile(r"£|\bGBP\b"), 1),
    ("CHF", re.compile(r"\bCHF\b"), 1),
]
MIN_SCORE = 3      # at least a header signal or three mentions
DOMINANCE = 2      # and twice the runner-up


def detect_currency(text: str) -> str | None:
    scores: Counter = Counter()
    for code, pattern, weight in _SIGNALS:
        scores[code] += weight * len(pattern.findall(text))
    if not scores:
        return None
    ranked = scores.most_common()
    top, score = ranked[0]
    runner = ranked[1][1] if len(ranked) > 1 else 0
    if score >= MIN_SCORE and score >= DOMINANCE * runner:
        return top
    return None


def apply_document_currency(stmt: Statement, text: str) -> None:
    found = detect_currency(text)
    if not found or found == stmt.currency:
        return
    if stmt.currency_source == "field":
        stmt.warnings.append(f"The file's currency field says {stmt.currency} but its text mostly shows "
                             f"{found}; kept {stmt.currency}. Please check.")
        return
    stmt.warnings.append(f"The statement shows amounts in {found}, not {stmt.institution}'s usual "
                         f"{stmt.currency}; using {found}.")
    stmt.currency = found
    stmt.currency_source = "document"
