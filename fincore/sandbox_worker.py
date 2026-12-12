"""The code that runs INSIDE the parsing sandbox (D20).

Input: an already-decrypted PDF (or CSV/TXT) on stdin; argv: <kind>.
Output: one JSON object on stdout: {"statement": {...}} or {"error": "<code>"}.
No passwords, no network, no store: only the parser registry and bank parsers.
Self-contained apart from fincore.parsers/models/money/extract, so it can be bundled
(see scripts/build_sandbox_bundle.py).
"""
from __future__ import annotations

import json
import sys


def parse_payload(payload: bytes, kind: str) -> dict:
    from fincore.extract import pdf_to_text
    from fincore.parsers import ParseError, UnsupportedFormat, parse_text
    from fincore.serialize import statement_to_dict

    try:
        if kind == "pdf":
            text = pdf_to_text(payload, [])  # already decrypted outside the sandbox
        else:
            text = payload.decode("utf-8-sig", errors="replace")
        return {"statement": statement_to_dict(parse_text(text, "sandbox"))}
    except UnsupportedFormat:
        return {"error": "unsupported"}
    except ParseError:
        return {"error": "parse"}
    except Exception:  # noqa: BLE001 - never echo file contents
        return {"error": "unreadable"}


def main() -> None:
    kind = sys.argv[1] if len(sys.argv) > 1 else "pdf"
    sys.stdout.write(json.dumps(parse_payload(sys.stdin.buffer.read(), kind)))


if __name__ == "__main__":
    main()
