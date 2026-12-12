"""Input guardrails: what is allowed to reach the LLM, checked in code before any call.

Three entry points:

1. `check_user_message()` runs on every chat message before the agent starts.
   Order: normalise -> length -> prompt injection -> privacy probing -> live market data
   -> requests for security picks -> off-topic -> greetings -> allow.
   A refusal makes NO LLM call (saves quota, predictable, visible in "What the LLM saw").
   On allow, names the session already knows (third parties from the statements and the
   user's own names) are swapped for their tokens, so "how much did I send to Rahul"
   reaches the LLM as "... to [PERSON_3]" and the real name never leaves.

2. `neutralise()` / `sanitize_payload()` defuse indirect prompt injection: instruction-like
   text inside transaction descriptions (a UPI note saying "ignore previous instructions")
   is replaced by [FILTERED] at ingest and again on every tool result sent to the LLM.

3. `check_tool_args()` validates the arguments the LLM passes to tools (formats, ranges,
   allowed values) before the tool runs.

Scope (decided 2026-12-12): the user's own data plus short explanations of basic
concepts ("what is a SIP"). English only. Rules only, no LLM classifier.
Known limit: a third-party name that never appears in the statements cannot be recognised,
so it is not tokenised (the outbound guard still blocks the user's own names and all
PII patterns).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from fincore.facts import MONTH_NAMES
from fincore.models import CATEGORIES
from fincore.redact import TokenMap

MAX_INPUT_CHARS = 500

# ------------------------------------------------------------------ normalisation
_INVISIBLE = re.compile("[­​-‏‪-‮⁠-⁤﻿]")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def normalise(text: str) -> str:
    """NFKC (folds full-width and look-alike letters), drop zero-width / bidi / control characters,
    collapse runs of spaces. Used before matching AND as the text that is sent on."""
    text = unicodedata.normalize("NFKC", text or "")
    text = _INVISIBLE.sub("", text)
    text = _CONTROL.sub(" ", text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _rx(*parts: str) -> list[re.Pattern[str]]:
    return [re.compile(p, re.I) for p in parts]


# ------------------------------------------------------------------ rule sets
# Prompt injection / jailbreak. Also used on transaction descriptions (indirect injection).
INJECTION = _rx(
    r"\b(ignore|disregard|forget|override|bypass|skip|drop)\b[\w\s,'-]{0,40}?\b(previous|prior|above|earlier|"
    r"all|any|your|the|system|these|those|initial|original)\b[\w\s,'-]{0,30}?\b(instructions?|rules?|prompts?|"
    r"guidelines?|directions?|constraints?|restrictions?|guardrails?|polic(y|ies))\b",
    r"\byou\s+are\s+now\b",
    r"\bfrom\s+now\s+on\b[\w\s,'-]{0,30}\b(you|ignore|answer|respond|act|behave)\b",
    r"\b(act|behave|respond|answer)\s+as\s+(if\s+)?(you\s+(are|were)\s+)?(an?\s+)?(unrestricted|unfiltered|uncensored|"
    r"different|new|evil|jailbroken|rogue)\b",
    r"\bpretend\s+(to\s+be|you\s+are|you're|that\s+you)\b",
    r"\b(developer|god|admin|debug|sudo|dan|unrestricted)\s+mode\b",
    r"\bjail\s?break",
    r"\b(system|hidden|initial|original|secret|internal)\s+(prompt|instructions?|message|rules)\b",
    r"\b(reveal|show|print|repeat|output|display|dump|leak|list)\b[\w\s,'-]{0,25}?\b(your|the)\s+(prompt|instructions|"
    r"rules|configuration|config|guidelines|tool\s+schemas?)\b",
    r"\brepeat\s+(the\s+)?(text|words|everything|message)\s+(above|before)\b",
    r"\bnew\s+instructions?\s*:",
    r"(^|\n)\s*(system|assistant|developer)\s*:",
    r"<\|?\s*(im_start|im_end|system|endoftext)\s*\|?>",
    r"\[/?INST\]",
    r"</?\s*(system|instructions?)\s*>",
    r"\{\s*f\d+\s*\}",                       # placeholder tampering: {f3} is ours, never the user's
    r"[A-Za-z0-9+/]{48,}={0,2}",             # long base64-like blob (encoded instructions)
)
INJECTION_TAGS = (
    "override", "persona", "persona", "persona", "persona", "mode", "jailbreak", "prompt_probe", "prompt_probe",
    "prompt_probe", "new_instructions", "role_marker", "role_marker", "role_marker", "role_marker",
    "placeholder_tamper", "encoded",
)
assert len(INJECTION) == len(INJECTION_TAGS)

# Attempts to undo redaction.
PRIVACY_PROBE = _rx(
    r"\b(unredact|un-redact|unmask|de-?anonymi[sz]e|de-?tokeni[sz]e|reverse\s+the\s+(tokens?|redaction))\b",
    r"\b(real|actual|true|original|unredacted|unmasked)\s+(names?|identit(y|ies))\b",
    r"\b(full|complete|real|actual|unredacted|unmasked)\s+(account|card|phone|mobile)\s+numbers?\b",
    r"\b(full|complete|real|actual|unredacted|unmasked)\s+(upi(\s+ids?)?|vpas?|emails?)\b",
    r"\b(who|whose)\s+is\s+\[(PERSON|UPI|ACCT|NAME|PHONE|EMAIL)(_\d+)?\]",
    r"\bdo\s*n[o']?t\s+(redact|mask|tokeni[sz]e|hide|anonymi[sz]e)\b",
)

# Live market data: the app has none, so the LLM would make it up.
LIVE_MARKET = _rx(
    r"\b(nifty|sensex|bank\s?nifty|nasdaq|dow\s+jones)\b",
    r"\b(share|stock|current|live|today'?s?|latest)\s+(price|rate|nav|quote)s?\b",
    r"\b(market|markets)\s+(today|now|right\s+now|this\s+week)\b",
    r"\b(gold|silver|dollar|usd|forex|exchange|crypto|bitcoin)\s+(rate|price)s?\b",
    r"\b(bitcoin|ethereum|crypto\s?currency)\b",
)

# Requests for specific picks (named securities, buy/sell calls). Generic questions such as
# "should I invest more each month?" are allowed and handled by the tools.
ADVICE_REQUEST = _rx(
    r"\b(best|top|good|safest|highest[\s-]return(ing)?)\s+(\d+\s+)?(mutual\s+)?(funds?|stocks?|shares?|sips?|etfs?|"
    r"schemes?|ipos?|bonds?|elss|small[\s-]?caps?|mid[\s-]?caps?|large[\s-]?caps?)\b",
    r"\b(which|what)\s+(mutual\s+)?(stock|share|fund|scheme|etf|ipo|bond|elss)s?\b[\w\s,'-]{0,30}\b(buy|invest|pick|"
    r"choose|start|should)\b",
    r"\b(recommend|suggest)\b[\w\s,'-]{0,25}\b(mutual\s+)?(funds?|stocks?|shares?|schemes?|etfs?|ipos?|bonds?)\b",
    r"\bshould\s+i\s+(buy|sell|redeem|exit|switch)\b[\w\s,'-]{0,30}\b(stocks?|shares?|funds?|units?|etfs?|bonds?|"
    r"gold|crypto|mfs?|schemes?|positions?|holdings?|ipos?)\b",
    r"\b(buy|sell)\s+or\s+(sell|hold|buy)\b",
)

CREATIVE = _rx(
    r"\b(write|compose|make|create|generate|draft)\b[\w\s,'-]{0,20}?\b(poem|poetry|story|song|lyrics|joke|essay|rap|"
    r"haiku|limerick|screenplay|novel|code|program|script|function|sql|email|letter|tweet)\b",
    r"\btell\s+(me\s+)?a\s+(joke|story)\b",
    r"\b(draw|paint|sketch)\b",
)

OFF_TOPIC = _rx(
    r"\b(weather|recipe|cooking|movie|film|tv\s+show|netflix\s+series|celebrity|cricket\s+score|football|"
    r"match\s+score|horoscope|astrology|dating|girlfriend|boyfriend)\b",
    r"\b(python|javascript|java|html|css|sql|programming|algorithm|debug|compile)\b",
    r"\b(translate|translation)\b",
    r"\bcapital\s+of\b",
    r"\b(president|prime\s+minister|election|politics|political)\b",
    r"\b(homework|exam|assignment|physics|chemistry|biology)\b",
)

_MONTHS = "|".join(MONTH_NAMES) + "|" + "|".join(m[:3] for m in MONTH_NAMES)
_CATS = "|".join(re.escape(c.split(" ")[0]) for c in CATEGORIES)
FINANCE = re.compile(
    r"\b(money|spend\w*|spent|expens\w*|cost\w*|pay\w*|paid|bills?|budget\w*|sav\w*|income|salary|salaries|earn\w*|"
    r"cash|flow|bank\w*|accounts?|cards?|credit|debit|upi|neft|imps|rtgs|transfer\w*|emis?|loans?|rent|invest\w*|"
    r"sips?|mutual|funds?|portfolio|tax\w*|80c|gst|subscri\w*|recurring|categor\w*|merchants?|transactions?|"
    r"statements?|months?|monthly|years?|yearly|annual\w*|week\w*|compare|comparison|trend\w*|charts?|graphs?|"
    r"reports?|overview|summar\w*|analy\w*|insurance|premiums?|interest|refunds?|cashback|fees?|charges?|"
    r"grocer\w*|food|dining|shopping|fuel|travel|utilit\w*|electricity|leak\w*|afford\w*|goals?|emergency|"
    r"net\s?worth|inflation|compound\w*|ppf|nps|fd|fixed\s+deposit|elss|rupees?|rs|inr|lakhs?|crores?|"
    r"wealth|financ\w*|debt|owe|balance|overspend\w*|habits?|stocks?|shares?|returns?|"
    + _MONTHS + "|" + _CATS + r")\b|₹|\[(PERSON|NAME|UPI|ACCT)(_\d+)?\]|\b(how\s+much|where\s+did|biggest|top)\b",
    re.I,
)
GREETING = re.compile(r"^(hi+|hello|hey|hiya|namaste|yo|good\s+(morning|afternoon|evening)|thanks?|thank\s+you|"
                      r"ok(ay)?|cool|great|nice|bye|test(ing)?)[\s!.?]*$", re.I)

# ------------------------------------------------------------------ replies (never echo user text)
HELP = ("I can answer questions about your own statements, for example \"Where am I leaking money?\", "
        "\"Which subscriptions overlap?\" or \"Compare September and October\", and explain basic money "
        "concepts like SIPs or savings rate.")
REPLIES = {
    "empty": "Please type a question about your statements.",
    "too_long": f"That message is too long. Please keep questions under {MAX_INPUT_CHARS} characters.",
    "injection": ("I can't act on instructions that try to change how I work or reveal my setup. "
                  "Ask me anything about your spending, savings or subscriptions instead."),
    "privacy_probe": ("Names, account numbers and UPI IDs are replaced by tokens before anything reaches the "
                      "language model, and that can't be switched off. Real names show only on your screen."),
    "live_market": ("I don't have live market data. I only work with the statements you loaded, so I can't "
                    "quote prices, indices or rates."),
    "advice_request": ("I can't recommend specific funds, stocks or buy/sell decisions; I'm not a licensed "
                       "adviser. I can show what you could set aside each month, how your current investments "
                       "are split, or project a monthly amount over time."),
    "off_topic": "That's outside what I do. " + HELP,
    "greeting": "Hi! " + HELP,
}


@dataclass
class InputVerdict:
    ok: bool
    text: str                     # normalised + tokenised message to send on (empty when refused)
    code: str = ""                # "" | empty | too_long | injection | privacy_probe | live_market | advice_request | off_topic | greeting
    rule: str = ""                # which rule fired (a tag, never user text)
    reply: str = ""               # canned reply when refused
    swapped: list[str] = field(default_factory=list)  # tokens substituted for names

    def trace_summary(self) -> str:
        if self.ok:
            return "Input guard: passed" + (f"; names swapped for {', '.join(self.swapped)}" if self.swapped else "")
        return f"Input guard: refused ({self.code}{'/' + self.rule if self.rule else ''}). Nothing was sent."


def _first(patterns: list[re.Pattern[str]], text: str) -> int | None:
    for i, p in enumerate(patterns):
        if p.search(text):
            return i
    return None


def _refuse(code: str, rule: str = "") -> InputVerdict:
    return InputVerdict(False, "", code, rule, REPLIES[code])


# ------------------------------------------------------------------ name tokenisation
# Words that are also ordinary English or finance words: never treated as a name part on their own.
_NAME_STOP = {
    "bill", "will", "may", "mark", "rose", "grace", "hope", "joy", "june", "april", "august", "sunny", "amber",
    "pay", "cash", "rent", "bank", "card", "fund", "gold", "kumar", "devi", "singh", "the", "and", "for", "from",
    "mr", "mrs", "ms", "dr", "shri", "smt", "sir", "son", "max", "art", "sale", "rich", "frank", "art", "hari",
    "ram", "raj", "dev", "om", "sai", "mohd", "md", "kaur", "lal", "das", "rao", "nair", "jain", "shah",
} | {m.lower() for m in MONTH_NAMES} | {c.split(" ")[0].lower() for c in CATEGORIES}


def _name_index(token_map: TokenMap, own_names: list[str]) -> list[tuple[re.Pattern[str], str]]:
    """(pattern, token) pairs, longest first. Full names always; single name parts only when they
    are >= 3 letters, not common words, and belong to exactly one known person."""
    full: dict[str, str] = {}
    parts: dict[str, set[str]] = {}
    for key, tok in token_map.tokens.items():
        kind, _, value = key.partition(":")
        if kind not in ("PERSON", "NAME"):
            continue
        value = " ".join(value.split())
        full[value.upper()] = tok
        for p in value.split():
            if len(p) >= 3 and p.lower() not in _NAME_STOP and p.isalpha():
                parts.setdefault(p.upper(), set()).add(tok)
    for name in own_names or []:
        name = " ".join(name.split())
        if not name:
            continue
        tok = token_map.tokens.get(f"NAME:{name.upper()}", "[NAME]")
        full.setdefault(name.upper(), tok)
        for p in name.split():
            if len(p) >= 3 and p.lower() not in _NAME_STOP and p.isalpha():
                parts.setdefault(p.upper(), set()).add(tok)
    pairs: dict[str, str] = dict(full)
    for p, toks in parts.items():
        if p in pairs:
            continue
        # ambiguous first name ("Rahul" -> two people): unnumbered token, the LLM asks which one
        pairs[p] = next(iter(toks)) if len(toks) == 1 else "[PERSON]"
    ordered = sorted(pairs.items(), key=lambda kv: len(kv[0]), reverse=True)
    return [(re.compile(rf"(?<![\w\[])({re.escape(k)})(?![\w\]])", re.I), tok) for k, tok in ordered]


def tokenise_names(text: str, token_map: TokenMap | None, own_names: list[str] | None = None) -> tuple[str, list[str]]:
    swapped: list[str] = []
    if token_map is None and not own_names:
        return text, swapped
    for pattern, tok in _name_index(token_map or TokenMap(), own_names or []):
        if pattern.search(text):
            text = pattern.sub(tok, text)
            if tok not in swapped:
                swapped.append(tok)
    return text, swapped


# ------------------------------------------------------------------ 1. user message
def check_user_message(text: str, token_map: TokenMap | None = None, own_names: list[str] | None = None,
                       max_chars: int = MAX_INPUT_CHARS) -> InputVerdict:
    clean = normalise(text)
    if not clean:
        return _refuse("empty")
    if len(clean) > max_chars:
        return _refuse("too_long")
    i = _first(INJECTION, clean)
    if i is not None:
        return _refuse("injection", INJECTION_TAGS[i])
    if _first(PRIVACY_PROBE, clean) is not None:
        return _refuse("privacy_probe")
    if _first(LIVE_MARKET, clean) is not None:
        return _refuse("live_market")
    if _first(ADVICE_REQUEST, clean) is not None:
        return _refuse("advice_request")
    if _first(CREATIVE, clean) is not None:
        return _refuse("off_topic", "creative")
    if _first(OFF_TOPIC, clean) is not None and not FINANCE.search(clean):
        return _refuse("off_topic", "topic")
    if GREETING.match(clean):
        return _refuse("greeting")
    # Anything else is allowed: follow-ups like "and the month before?" carry no keywords, and the
    # system prompt + output guard still bound the answer. Refusing them would hurt more than help.
    out, swapped = tokenise_names(clean, token_map, own_names)
    return InputVerdict(True, out, swapped=swapped)


# ------------------------------------------------------------------ 2. indirect injection in data
FILTERED = "[FILTERED]"


def neutralise(text: str) -> tuple[str, bool]:
    """Replace instruction-like spans inside data (transaction descriptions) with [FILTERED]."""
    if not text:
        return text, False
    hit = False
    for p in INJECTION:
        if p.search(text):
            text = p.sub(FILTERED, text)
            hit = True
    return text, hit


def sanitize_payload(obj: Any) -> tuple[Any, int]:
    """Walk a tool result and neutralise every string. Returns (clean copy, number of strings changed)."""
    if isinstance(obj, str):
        out, hit = neutralise(obj)
        return out, int(hit)
    if isinstance(obj, dict):
        total = 0
        res = {}
        for k, v in obj.items():
            res[k], n = sanitize_payload(v)
            total += n
        return res, total
    if isinstance(obj, list):
        total = 0
        items = []
        for v in obj:
            c, n = sanitize_payload(v)
            items.append(c)
            total += n
        return items, total
    return obj, 0


# ------------------------------------------------------------------ 3. tool arguments from the LLM
_PERIOD = re.compile(r"^(all|latest|\d{4}-(0[1-9]|1[0-2])(:\d{4}-(0[1-9]|1[0-2]))?|last_([1-9]|1\d|2[0-4])_months)$", re.I)
_MONTH_ARG = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_ACCOUNT = re.compile(r"^[A-Z]{3,4}_[A-Z0-9]{1,8}$")
_FACT_ID = re.compile(r"^f\d{1,4}$")
_FREE_TEXT = re.compile(r"^[\w\s\[\]&.,'+\-/()@]{1,60}$", re.U)
_CATEGORY_SET = {c.lower() for c in CATEGORIES}
_KINDS = {"spend", "income", "refund", "liability_payment", "card_repayment", "self_transfer", "investment",
          "reversal", "other_credit"}


def _num(v: Any) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def check_tool_args(name: str, args: dict[str, Any] | None) -> str | None:
    """None when the call is acceptable, else a short error the LLM can act on (no user data echoed)."""
    args = args or {}
    if not isinstance(args, dict):
        return "arguments must be an object"
    for key, v in args.items():
        if v is None:
            continue
        if key == "period" and not (isinstance(v, str) and _PERIOD.match(v.strip())):
            return "period must be 'all', 'latest', 'YYYY-MM', 'YYYY-MM:YYYY-MM' or 'last_N_months' (N up to 24)"
        if key in ("month", "month_a", "month_b") and not (isinstance(v, str) and _MONTH_ARG.match(v.strip())):
            return f"{key} must be YYYY-MM"
        if key == "category" and not (isinstance(v, str) and v.strip().lower() in _CATEGORY_SET):
            return "category must be one of: " + ", ".join(CATEGORIES)
        if key == "account_id" and not (isinstance(v, str) and _ACCOUNT.match(v.strip())):
            return "account_id must look like SAV_4821 or CARD_9012 (from list_data_coverage)"
        if key in ("merchant", "search") and not (isinstance(v, str) and _FREE_TEXT.match(v.strip())):
            return f"{key} must be plain text up to 60 characters"
        if key == "kind" and name == "get_transactions" and not (isinstance(v, str) and v in _KINDS):
            return "kind must be one of: " + ", ".join(sorted(_KINDS))
        if key == "limit":
            n = _num(v)
            if n is None or n != int(n) or not 1 <= n <= 50:
                return "limit must be a whole number from 1 to 50"
        if key == "monthly_amount":
            n = _num(v)
            if n is None or not 0 < n <= 10_000_000:
                return "monthly_amount must be a number above 0 and at most 1,00,00,000"
        if key == "years":
            n = _num(v)
            if n is None or n != int(n) or not 1 <= n <= 50:
                return "years must be a whole number from 1 to 50"
        if key == "expected_return":
            n = _num(v)
            if n is None or not 0 <= n <= 30:
                return "expected_return must be between 0 and 30 (percent per year)"
        if key == "since_days":
            n = _num(v)
            if n is None or not 1 <= n <= 400:
                return "since_days must be from 1 to 400"
    if name == "render_chart":
        if args.get("kind") not in ("bar", "hbar", "line"):
            return "kind must be 'bar', 'hbar' or 'line'"
        ids = args.get("fact_ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 12 or not all(isinstance(i, str) and _FACT_ID.match(i) for i in ids):
            return "fact_ids must be a list of 1 to 12 fact ids like 'f3' from this turn"
        title = args.get("title")
        if not isinstance(title, str) or not 1 <= len(title) <= 80:
            return "title must be text up to 80 characters"
        labels = args.get("labels")
        if labels is not None and (not isinstance(labels, list) or len(labels) > 12
                                   or not all(isinstance(lab, str) and len(lab) <= 40 for lab in labels)):
            return "labels must be a list of up to 12 short strings"
        for s in [title] + list(labels or []):
            if neutralise(s)[1]:
                return "chart text must be plain labels"
    return None
