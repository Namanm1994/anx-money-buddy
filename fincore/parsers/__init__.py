"""Importing this package registers the built-in parsers."""
from fincore.parsers import synthetic, generic_csv, indian_banks  # noqa: F401  (registration side effect)
from fincore.parsers.base import (  # noqa: F401
    ParseError, StatementParser, UnsupportedFormat, detect, parse_text, register, registered,
)
