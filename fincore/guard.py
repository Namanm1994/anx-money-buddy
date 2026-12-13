"""Outbound guard: the last check before anything leaves for an LLM (D16).

Scans every decoded string in the outgoing payload (F19: not the json.dumps blob),
including the user's own name list (F10). On a hit the call is blocked, nothing is
sent, and only the PII *type* and time are logged, never the value.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

from fincore.redact import PATTERNS, TOKEN_RE

log = logging.getLogger("fincore.guard")

# Types the guard blocks on. REF/ACCT digit runs are included: a raw 9-18 digit
# run in an outbound prompt is never legitimate (amounts are formatted with commas).
GUARD_TYPES = {"EMAIL", "UPI", "PAN", "IFSC", "AADHAAR", "CARD", "PHONE", "REF", "ACCT", "IBAN", "NAME"}
LABELS = {
    "EMAIL": "email address", "UPI": "UPI ID", "PAN": "PAN", "IFSC": "IFSC code",
    "AADHAAR": "Aadhaar number", "CARD": "card number", "PHONE": "phone number",
    "REF": "reference number", "ACCT": "account number", "NAME": "personal name", "IBAN": "IBAN",
}


@dataclass
class GuardHit:
    pii_type: str
    source: str  # "user" (their own chat message) | "pipeline" (redaction gap)

    @property
    def label(self) -> str:
        return LABELS.get(self.pii_type, self.pii_type.lower())


class GuardBlocked(Exception):
    def __init__(self, hit: GuardHit):
        super().__init__(f"blocked: {hit.label} ({hit.source})")
        self.hit = hit


def _strings(obj: Any):
    if isinstance(obj, str):
        # tool results are JSON strings: decode so we scan real values (F19)
        stripped = obj.strip()
        if stripped[:1] in "[{":
            try:
                yield from _strings(json.loads(stripped))
                return
            except ValueError:
                pass
        yield obj
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)


class OutboundGuard:
    def __init__(self, own_names: list[str] | None = None):
        parts: set[str] = set()
        for full in own_names or []:
            parts.add(full)
            parts.update(p for p in full.split() if len(p) >= 3)
        self._names = [re.compile(rf"\b{re.escape(p)}\b", re.I) for p in parts if p]

    def scan_text(self, text: str) -> str | None:
        clean = TOKEN_RE.sub(" ", text)
        for kind, pattern in PATTERNS:
            if kind in GUARD_TYPES and pattern.search(clean):
                return kind
        for name_re in self._names:
            if name_re.search(clean):
                return "NAME"
        return None

    def check_messages(self, messages: list[dict[str, Any]]) -> None:
        """Raise GuardBlocked if any message string carries PII."""
        for msg in messages:
            source = "user" if msg.get("role") == "user" and msg.get("_origin") == "user" else "pipeline"
            for s in _strings({k: v for k, v in msg.items() if not k.startswith("_")}):
                kind = self.scan_text(s)
                if kind:
                    hit = GuardHit(kind, source)
                    log.warning("outbound guard blocked type=%s source=%s t=%d", kind, source, int(time.time()))
                    raise GuardBlocked(hit)
