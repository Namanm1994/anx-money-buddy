"""Placeholder validator + substitution (D12).

The LLM writes numbers only as {fN}. This module:
  1. fails any placeholder that is not a fact from THIS turn (D13)
  2. fails any raw number the LLM typed itself, except list numbering, years,
     numbers quoted from the user's question, and digits inside identifiers (CARD_9012)
  3. fails month names outside the periods returned this turn
  4. on success, swaps each {fN} for the fact's exact display string
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from fincore.facts import MONTH_NAMES, FactSheet

PLACEHOLDER = re.compile(r"\{(f\d+)\}")
_NUMBER = re.compile(r"(?<![A-Za-z_\d.,])\d(?:[\d,]*\d)?(?:\.\d+)?(?![A-Za-z_\d])")
_LIST_NUM = re.compile(r"^(\s*)\d{1,2}[.)]\s", re.M)
_YEAR = re.compile(r"^(19|20)\d{2}$")
_MONTH = re.compile(r"\b(" + "|".join(MONTH_NAMES) + r")\b(?:\s+(\d{4}))?", re.I)
# a number word right after a currency sign is never OK, even inside a word
_CURRENCY_NUMBER = re.compile(r"(?:₹|Rs\.?|INR|€|EUR|£|GBP|\$|USD)\s*\d")


@dataclass
class ValidationResult:
    ok: bool
    text: str  # rendered text when ok, the raw text otherwise
    errors: list[str] = field(default_factory=list)
    used_facts: list[str] = field(default_factory=list)


def _question_numbers(question: str) -> set[str]:
    return {m.group(0).replace(",", "") for m in _NUMBER.finditer(question or "")}


def validate(text: str, facts: FactSheet, question: str = "") -> ValidationResult:
    errors: list[str] = []
    if not text or not text.strip():
        return ValidationResult(False, text or "", ["empty answer"])
    used = PLACEHOLDER.findall(text)
    for fid in used:
        if facts.get(fid) is None:
            errors.append(f"unknown placeholder {{{fid}}}: only cite facts returned by tools in this turn")
    stripped = PLACEHOLDER.sub(" ", text)
    stripped = _LIST_NUM.sub(r"\1", stripped)
    allowed = _question_numbers(question)
    if _CURRENCY_NUMBER.search(stripped):
        errors.append("typed a currency amount: use the {fN} placeholder instead")
    for m in _NUMBER.finditer(stripped):
        raw = m.group(0)
        if _YEAR.match(raw) or raw.replace(",", "") in allowed:
            continue
        errors.append(f"raw number '{raw}' typed: replace it with the matching {{fN}} placeholder")
    for m in _MONTH.finditer(stripped):
        month_idx = MONTH_NAMES.index(m.group(1).capitalize()) + 1
        year = m.group(2)
        ok = any(
            int(ym[5:7]) == month_idx and (year is None or ym[:4] == year) for ym in facts.months
        )
        if not ok and m.group(1).lower() not in (question or "").lower():
            errors.append(f"month '{m.group(0)}' is outside the periods returned by tools this turn")
        elif not ok and year and not any(ym[:4] == year for ym in facts.months):
            errors.append(f"month '{m.group(0)}' is outside the periods returned by tools this turn")
    errors = list(dict.fromkeys(errors))
    if errors:
        return ValidationResult(False, text, errors, used)
    rendered = PLACEHOLDER.sub(lambda mm: facts.get(mm.group(1)).display, text)  # type: ignore[union-attr]
    return ValidationResult(True, rendered, [], sorted(set(used), key=lambda s: int(s[1:])))


def raw_facts_fallback(facts: FactSheet, limit: int = 30) -> str:
    """Fail-closed answer: the exact tool numbers, no LLM prose (D12, D16)."""
    if not len(facts):
        return "No figures were computed for this request."
    # headline figures first: labels without a month name (totals) before per-month rows
    ordered = sorted(facts.facts.values(), key=lambda f: (f.kind == "month" or bool(_MONTH.search(f.label)),))
    rows = [f"- {f.label}: {f.display}" for f in ordered[:limit]]
    more = len(facts) - limit
    if more > 0:
        rows.append(f"- … and {more} more figures")
    return "\n".join(rows)
