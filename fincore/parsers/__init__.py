"""Importing this package registers the built-in parsers.

Order matters: detect() returns the first parser whose header check matches, so specific
bank layouts come first and the generic fallbacks (CAMT.053, MT940, any-CSV) come last.
"""
from fincore.parsers import synthetic, generic_csv, indian_banks, european_banks  # noqa: F401  (registration)
from fincore.parsers.base import (  # noqa: F401
    ParseError, StatementParser, UnsupportedFormat, detect, parse_text, register, registered,
)

european_banks.register_european()
indian_banks.register_generic()
european_banks.register_fallbacks()
