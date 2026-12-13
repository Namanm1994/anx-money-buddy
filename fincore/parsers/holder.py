"""Find the account holder's name in a statement header, so it can be masked without a profile.

Statements print the holder near the top: "MR NAMAN MEHTA", "Name : Naman Mehta", "Customer Name",
"Account Holder", "Kontoinhaber", "Titulaire du compte", "Titular". The names found go back to the
host with the parsed rows (never stored as such) and are added to the redactor for that file,
like profile names. The token map then remembers them, so later files and the outbound guard
also catch them.
"""
from __future__ import annotations

import re

_TITLE = r"(?:MR|MRS|MS|MISS|SHRI|SMT|KUMARI|M/S|HERR|FRAU|M\.|MME|SR|SRA|DHR|MEVR)\.?"
_WORD = r"[A-Z][A-Za-z'\-]+"
_NAME = rf"{_WORD}(?:\s+(?:{_WORD}|[A-Z]\.?)){{1,3}}"
_STOP = {"ACCOUNT", "BRANCH", "STATEMENT", "CUSTOMER", "ADDRESS", "BANK", "LIMITED", "NO", "NUMBER", "ID",
         "IFSC", "MICR", "CARD", "PERIOD", "DATE", "FROM", "TO", "TYPE", "OTHER", "SAVINGS", "CURRENT", "JOINT",
         "HOLDERS", "NOMINATION", "REGISTERED", "IBAN", "BIC", "KONTO", "SEITE", "PAGE", "DETAILS", "OF"}
_LABELED = re.compile(rf"(?i:customer\s+name|account\s+holder(?:\s+name)?|a/c\s+holder|name\s+of\s+(?:the\s+)?"
                      rf"customer|card\s*holder(?:\s+name)?|primary\s+card\s*holder|kontoinhaber(?:in)?|"
                      rf"titulaire(?:\s+du\s+compte)?|titular|rekeninghouder|name)\s*[:\-]\s*(?:{_TITLE}\s+)?({_NAME})")
# ICICI: "Account Number : XXXXXXXX7731 - INR - Test User"
_ICICI = re.compile(rf"(?i:account\s+number)\s*:?\s*[X\d]+\s*-\s*[A-Z]{{3}}\s*-\s*({_NAME})")
_TITLED = re.compile(rf"^\s*{_TITLE}\s+({_NAME})")


def _trim(name: str) -> str:
    words = []
    for w in name.split():
        if w.strip(".").upper() in _STOP:
            break
        words.append(w)
    return " ".join(words).strip(" .,-")


def holder_names(text: str, max_lines: int = 40) -> list[str]:
    """Names in the header area (first lines of the document). At most 3, each 2-4 words."""
    found: list[str] = []
    for line in text.splitlines()[:max_lines]:
        for m in list(_LABELED.finditer(line)) + list(_ICICI.finditer(line)) + ([_TITLED.match(line)] if _TITLED.match(line) else []):
            name = _trim(m.group(1))
            if 2 <= len(name.split()) <= 4 and len(name) <= 60 and name.upper() not in (n.upper() for n in found):
                found.append(name)
    return found[:3]
