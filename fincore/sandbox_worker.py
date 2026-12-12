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


def deny_network() -> None:
    """Defence in depth for the local-subprocess backend: the parser process cannot open sockets."""
    import socket

    def _blocked(*_a, **_k):
        raise OSError("network access is disabled in the parsing sandbox")

    socket.socket = _blocked  # type: ignore[assignment,misc]
    socket.create_connection = _blocked  # type: ignore[assignment]
    socket.getaddrinfo = _blocked  # type: ignore[assignment]


def limit_memory(max_mb: int) -> None:
    """POSIX only (the Docker image): cap the address space of the parser process."""
    try:
        import resource
    except ImportError:  # Windows dev machines: timeout still applies
        return
    limit = max_mb * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


def main() -> None:
    kind = sys.argv[1] if len(sys.argv) > 1 else "pdf"
    max_mb = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    if max_mb:
        limit_memory(max_mb)
    deny_network()
    sys.stdout.write(json.dumps(parse_payload(sys.stdin.buffer.read(), kind)))


if __name__ == "__main__":
    main()
