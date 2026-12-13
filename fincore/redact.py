"""Regex + positional redaction with typed, numbered, per-session tokens (D8).

Runs AFTER categorisation (F8) and BEFORE storage, so stored descriptions, tool
outputs, MCP responses and LLM prompts only ever see tokens.

Token map: the same raw value always gets the same token within a session
([UPI_1], [ACCT_2] ...). UTR / reference numbers become an unnumbered [REF] (F9).
D15 (full PII list + leak test on real data) and N3 (third-party names in
narrations) are parked; the rules below are the current best effort and the
leak test in tests/ covers every planted value in the synthetic data.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from fincore.categorize import (PERSONISH, business_hint, investment_platform, is_merchant_vpa,
                                is_merchant_vpa_pattern, match_merchant, parse_upi)

TOKEN_RE = re.compile(r"\[(?:[A-Z]+)(?:_\d+)?\]")

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[A-Za-z][\w.]*\b")),
    ("UPI", re.compile(r"\b[\w.]{2,}@(?:[A-Za-z]{2,}\b|(?=[/\s]|$))")),  # also a handle cut at "@"  # no hyphen: HDFC writes UPI-<payee>-<vpa>
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")),
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("IFSC", re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")),
    ("AADHAAR", re.compile(r"\b\d{4}[ -]\d{4}[ -]\d{4}\b")),
    ("CARD", re.compile(r"\b\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{1,7}\b|\b\d{15,16}\b")),
    ("PHONE", re.compile(r"\+\d{1,3}[\s-]?\(?\d{1,4}\)?(?:[\s-]?\d){6,11}\b"  # +CC any country, spaced or not
                         r"|(?<!\d)[6-9]\d{4}[\s-]\d{5}(?!\d)|\b[6-9]\d{9}\b")),
    # number after an A/c label, also when masked ("A/c No: XXXXXXXX7731", "Account Number 50100123454821")
    ("ACCT", re.compile(r"((?i:\b(?:a/c|acct|account|kontonummer|konto-nr|n[°o]\s*de\s*compte))\.?\s*"
                        r"(?i:no|number|num|nr)?\.?\s*[:#\-]?\s*)([X*\dx][X*\dx \-]{4,22}\d)\b")),
    # masked card numbers: 4315XXXXXXXX2208, 000485498XXXXXX1234, 4893 77XX XXXX 9012
    ("CARD", re.compile(r"\b\d{4,9}[Xx*]{4,8}\d{4}\b|\b\d{4} ?\d{2}[Xx*]{2} ?[Xx*]{4} ?\d{4}\b")),
    # title + block-letter name: "MR NAMAN MEHTA", "SMT A K SHARMA"
    ("NAME", re.compile(r"\b(?:MR|MRS|MS|MISS|SHRI|SMT|KUMARI)\.?\s+[A-Z][A-Z.]*(?:\s+[A-Z][A-Z.]*){0,3}\b")),
    ("REF", re.compile(r"\b\d{12}\b")),
    ("ACCT", re.compile(r"\b\d{9,18}\b")),
]
UNNUMBERED = {"REF", "IFSC"}
_NON_PERSON_WORDS = {
    "LTD", "LIMITED", "PVT", "BANK", "SALARY", "PAYMENT", "TRANSFER", "INTEREST", "REFUND",
    "CHARGES", "SERVICES", "TECHNOLOGIES", "INDIA", "CREDIT", "DEBIT", "CARD", "BILL", "NEFT",
    "IMPS", "RTGS", "SELF", "ACCOUNT", "CORP", "INC", "LLP", "DEPOSIT", "SHARE", "TOP", "FEE",
    # European legal forms and booking words (SEPA counterparties)
    "SEPA", "GMBH", "AG", "KG", "SE", "SA", "SAS", "SARL", "SL", "SPA", "SRL", "BV", "NV", "PLC", "EV",
    "MARKT", "LASTSCHRIFT", "GUTSCHRIFT", "UEBERWEISUNG", "DAUERAUFTRAG", "ENTGELT", "ZINSEN", "VIREMENT",
    "PRELEVEMENT", "RECIBO", "TRANSFERENCIA", "OVERBOEKING", "INCASSO",
}


def _sub(token_map: "TokenMap", kind: str, m: re.Match) -> str:
    """Token for a match; a pattern with two groups keeps its label (group 1) and tokenises group 2."""
    if kind == "UPI" and is_merchant_vpa_pattern(m.group(0)):
        return m.group(0)
    if m.re.groups == 2:
        return m.group(1) + token_map.token(kind, m.group(2))
    return token_map.token(kind, m.group(0))


_TITLE_LEAD = re.compile(r"^(?:MR|MRS|MS|MISS|SHRI|SMT|KUMARI)\.?\s+[A-Za-z]", re.I)
_UTR = re.compile(r"[A-Z]{4}[A-Z0-9]?\d{9,}", re.I)  # NEFT/RTGS UTR: bank code + digits (IDIBH27260179305)

_TRANSFER_TO = re.compile(r"(\b(?:TRANSFER\s+TO|TRANSFER\s+FROM|TRF\s+TO|TRF\s+FROM|BY\s+TRANSFER|TO|FROM|SENT\s+TO|"
                          r"RECEIVED\s+FROM)[\s:\-]+)([A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+){1,3})")


@dataclass
class TokenMap:
    """value -> token, per session. Persisted by the store (shared by UI and MCP, F13)."""
    tokens: dict[str, str] = field(default_factory=dict)
    counters: dict[str, int] = field(default_factory=dict)

    def token(self, kind: str, value: str) -> str:
        if kind in UNNUMBERED:
            return f"[{kind}]"
        key = f"{kind}:{value.strip().upper()}"
        if key not in self.tokens:
            self.counters[kind] = self.counters.get(kind, 0) + 1
            self.tokens[key] = f"[{kind}_{self.counters[kind]}]"
        return self.tokens[key]

    def reveal(self, text: str, kinds: tuple[str, ...] = ("PERSON", "NAME")) -> str:
        """Local display only: put real names back in place of their tokens (never sent anywhere).
        Account, card, UPI and other identifiers stay tokenised."""
        back = {tok: key.split(":", 1)[1].title() for key, tok in self.tokens.items()
                if key.split(":", 1)[0] in kinds}
        if not back:
            return text
        return TOKEN_RE.sub(lambda m: back.get(m.group(0), m.group(0)), text)

    def load(self, rows: list[tuple[str, str]]) -> None:
        for key, tok in rows:
            self.tokens[key] = tok
            kind = key.split(":", 1)[0]
            n = int(tok.strip("[]").rsplit("_", 1)[1]) if "_" in tok else 0
            self.counters[kind] = max(self.counters.get(kind, 0), n)


def _looks_like_person(segment: str) -> bool:
    s = segment.strip()
    if not PERSONISH.match(s):
        return False
    words = s.upper().split()
    return (not any(w in _NON_PERSON_WORDS for w in words) and match_merchant(s) is None
            and not business_hint(s)[0] and investment_platform(s) is None)


class Redactor:
    def __init__(self, token_map: TokenMap | None = None, own_names: list[str] | None = None,
                 extra_values: dict[str, list[str]] | None = None):
        self.map = token_map or TokenMap()
        names: set[str] = set()
        for full in own_names or []:
            names.add(full.strip())
            names.update(p for p in full.split() if len(p) >= 3)
        self._name_res = [re.compile(rf"\b{re.escape(n)}\b", re.I) for n in sorted(names, key=len, reverse=True) if n]
        self._extra = extra_values or {}

    # ---- positional rules (F7, N3) ----
    def _redact_upi(self, text: str) -> str | None:
        upi = parse_upi(text)
        if not upi:
            return None
        payee, vpa = upi["payee"], upi["vpa"]
        # Businesses keep their name (shop names are public trading names, agreed 2026-12-12); only
        # payees that look like private individuals become [PERSON_n].
        merchant = (is_merchant_vpa(vpa) or match_merchant(payee) is not None or business_hint(payee, vpa)[0]
                    or investment_platform(f"{payee} {vpa}") is not None)  # brokers, AMCs, NPS: company names
        if not payee:
            payee_out = ""
        elif _TITLE_LEAD.match(payee) or TOKEN_RE.search(payee):  # "Mrs Asha [NAME_1]": family of the holder
            payee_out = self.map.token("PERSON", payee)
        elif merchant:
            payee_out = payee
        else:
            payee_out = self.map.token("PERSON", payee)
        vpa_out = vpa if is_merchant_vpa(vpa) else (self.map.token("UPI", vpa) if vpa else "")
        note = self._regex(upi.get("note") or "")
        return "/".join(["UPI", "[REF]" if upi["ref"] else "", payee_out, vpa_out] + ([note] if note else []))

    def _redact_named_transfer(self, text: str) -> str:
        """'TRANSFER TO RAHUL SHARMA', 'BY TRANSFER-ANITA DESAI', 'FROM PRIYA K': the words after a transfer verb
        are a person unless they look like a business or a known merchant."""
        def sub(m):
            name = m.group(2)
            return m.group(1) + (self.map.token("PERSON", name) if _looks_like_person(name) else name)
        return _TRANSFER_TO.sub(sub, text)

    def _redact_bank_transfer(self, text: str) -> str:
        if re.match(r"^SEPA-", text.strip(), re.I):  # SEPA-<counterparty>-<purpose>: only the party can be a person
            head, _, rest = text.strip()[5:].partition("-")
            party = self.map.token("PERSON", head) if _looks_like_person(head) else head
            return "SEPA-" + party + ("-" + rest if rest else "")
        if not re.search(r"(?:^|\s)(NEFT|IMPS|RTGS)\b", text.strip(), re.I):
            return text
        parts = re.split(r"([-/])", text)
        return "".join(self.map.token("PERSON", p) if _looks_like_person(p) else "[REF]" if _UTR.fullmatch(p.strip())
                       else p for p in parts)

    def _regex(self, text: str) -> str:
        for name_re in self._name_res:
            text = name_re.sub(lambda m: self.map.token("NAME", m.group(0)), text)
        for kind, values in self._extra.items():
            for v in values:
                if v:
                    text = re.sub(re.escape(v), lambda m, k=kind: self.map.token(k, m.group(0)), text, flags=re.I)
        for kind, pattern in PATTERNS:
            text = pattern.sub(lambda m, k=kind: _sub(self.map, k, m), text)
        return text

    def _own_names(self, text: str) -> str:
        for name_re in self._name_res:
            text = name_re.sub(lambda m: self.map.token("NAME", m.group(0)), text)
        return text

    def redact(self, text: str) -> str:
        if not text:
            return text
        text = self._own_names(text)  # the holder's own name first, so it is always [NAME_n] (guard learns it)
        upi = self._redact_upi(text)
        if upi is not None:
            return upi
        return self._regex(self._redact_named_transfer(self._redact_bank_transfer(text)))
