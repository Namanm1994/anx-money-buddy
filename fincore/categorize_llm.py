"""Categorise fallback (D6): rules first; only the leftover UNIQUE merchant names go to the LLM.

- Input is redacted descriptions only (this runs after redaction), reduced to a merchant key:
  tokens, digits and rail words (UPI, POS, NEFT ...) removed.
- Person-like payees are never sent: rules already file person-like UPI payees as "Transfer to
  person", and any description that carries a [PERSON_n]/[NAME_n] token is skipped.
- One batched call through the guarded path (outbound guard + trace), fixed category enum plus
  "unknown". Answers are cached as rules (merchant_cache, source "ai_suggested") so the same
  merchant is never asked twice, and rows are marked AI-suggested in the UI.
- Best effort: any LLM error, guard block or bad JSON leaves rows as "Uncategorised".
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Callable

from fincore.guard import GuardBlocked, OutboundGuard
from fincore.llm.client import GuardedLLM, LLMClient, LLMError
from fincore.models import CATEGORIES, TxnKind
from fincore.redact import TOKEN_RE
from fincore.store import Store

MAX_BATCH = 40
ALLOWED = [c for c in CATEGORIES if c not in ("Income", "Transfers", "Transfer to person", "Uncategorised")]
_RAIL_WORDS = {"UPI", "POS", "NEFT", "IMPS", "RTGS", "ECOM", "TXN", "REF", "PURCHASE", "DR", "CR", "VPS", "ACH",
               "NACH", "INB", "MMT", "BIL", "ONL", "PAYMENT", "TO", "BY", "AT", "IN", "INR", "RS"}
# UPI handle words (the part after @) carry no merchant meaning
_HANDLE_WORDS = {"YBL", "IBL", "AXL", "PAYTM", "OKAXIS", "OKHDFCBANK", "OKICICI", "OKSBI", "OKBIZAXIS", "OKBIZICICI",
                 "HDFCBANK", "ICICI", "AXISBANK", "SBI", "UPI", "APL", "FBPE", "PTHDFC", "PTYES", "PTAXIS", "PTSBI",
                 "YESBANKLTD", "IKWIK", "KOTAK", "ORDER", "NA"}
_PERSON_TOKEN = re.compile(r"\[(?:PERSON|NAME)_\d+\]")

SYSTEM = """MODE: CATEGORIZE
You label merchant names from bank statements with one spending category.
Allowed categories: {cats}, unknown.
Reply with ONLY a JSON object mapping each given merchant name to one allowed category.
Use "unknown" when unsure. Do not add any other text."""


def merchant_key(description: str) -> str | None:
    """Redacted description -> short merchant key, or None if it should never be sent."""
    if _PERSON_TOKEN.search(description):
        return None
    text = TOKEN_RE.sub(" ", description.upper())
    words: list[str] = []
    for w in re.split(r"[^A-Z&]+", text):
        if len(w) <= 1 or w in _RAIL_WORDS or w in _HANDLE_WORDS or set(w) == {"X"} or w in words:
            continue  # rail words, UPI handles, card masks like XXXX, repeats
        words.append(w)
    if not words:
        return None
    return " ".join(words[:4])


@dataclass
class CategorizeResult:
    asked: int = 0
    from_cache: int = 0
    updated: int = 0
    status: str = "ok"  # ok | none | skipped | blocked | error
    trace: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def categorize_unknown(store: Store, client: LLMClient | Callable[[], LLMClient],
                       own_names: list[str] | None = None) -> CategorizeResult:
    """`client` may be a factory: it is only called (and the LLM budget only spent) when a
    merchant actually needs asking."""
    res = CategorizeResult()
    pending: dict[str, list[str]] = {}
    for t in store.transactions():
        if t.kind == TxnKind.SPEND and t.category == "Uncategorised":
            key = merchant_key(t.description)
            if key:
                pending.setdefault(key, []).append(t.id)
    if not pending:
        res.status = "none"
        return res

    cache = store.merchant_rules()
    answers = {k: cache[k] for k in pending if k in cache}
    res.from_cache = len(answers)
    ask = [k for k in pending if k not in cache][:MAX_BATCH]
    if ask:
        try:
            if callable(client) and not hasattr(client, "chat"):
                client = client()
        except LLMError:
            res.status = "skipped"
            return res
        res.asked = len(ask)
        llm = GuardedLLM(client, OutboundGuard(own_names))
        try:
            resp = llm.chat([{"role": "system", "content": SYSTEM.format(cats=", ".join(ALLOWED))},
                             {"role": "user", "content": "Merchants:\n" + json.dumps(ask, ensure_ascii=False)}])
            got = _parse(resp.content or "", ask)
            for k in ask:  # cache every answer, "unknown" too, so a merchant is never asked twice
                store.put_merchant_rule(k, got.get(k, "unknown"), "ai_suggested")
            answers.update(got)
        except GuardBlocked:
            res.status = "blocked"
        except LLMError:
            res.status = "error"
        res.trace = [e.to_dict() for e in llm.trace]

    updates = [(cat, tid) for k, cat in answers.items() if cat in ALLOWED for tid in pending[k]]
    store.set_categories(updates, "ai_suggested")
    res.updated = len(updates)
    return res


def _parse(text: str, asked: list[str]) -> dict[str, str]:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    allowed = {c.lower(): c for c in ALLOWED}
    out = {}
    for k in asked:
        v = data.get(k)
        if isinstance(v, str):
            out[k] = allowed.get(v.strip().lower(), "unknown")
    return out
