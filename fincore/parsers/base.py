"""Pluggable parser interface + registry.

Format detection is by header text; unknown files are rejected as unsupported
(D1 proposal, parked). Bank-specific parsers (P3) plug in with `register()`.
"""
from __future__ import annotations

from abc import ABC, abstractmethod

from fincore.models import Statement


class UnsupportedFormat(ValueError):
    pass


class ParseError(ValueError):
    pass


class StatementParser(ABC):
    format_id: str = ""
    label: str = ""

    @abstractmethod
    def detect(self, text: str) -> bool:
        """Cheap header check on the extracted text."""

    @abstractmethod
    def parse(self, text: str, file_id: str) -> Statement:
        """Return a Statement with raw (unredacted, uncategorised) transactions."""


_REGISTRY: list[StatementParser] = []


def register(parser: StatementParser) -> StatementParser:
    if any(p.format_id == parser.format_id for p in _REGISTRY):
        raise ValueError(f"duplicate parser {parser.format_id}")
    _REGISTRY.append(parser)
    return parser


def registered() -> list[StatementParser]:
    return list(_REGISTRY)


def detect(text: str) -> StatementParser:
    for parser in _REGISTRY:
        if parser.detect(text):
            return parser
    raise UnsupportedFormat("unsupported statement format")


def parse_text(text: str, file_id: str) -> Statement:
    parser = detect(text)
    stmt = parser.parse(text, file_id)
    stmt.format_id = parser.format_id
    from fincore.parsers.currency import apply_document_currency
    apply_document_currency(stmt, text)
    from fincore.parsers.holder import holder_names
    stmt.holder_names = holder_names(text)
    for i, txn in enumerate(stmt.transactions):
        txn.assign_id(i)
    return stmt
