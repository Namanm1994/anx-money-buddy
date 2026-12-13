"""The code that runs INSIDE the parsing sandbox (D20).

Input: an already-decrypted PDF (or CSV/TXT/XML) on stdin; argv: <kind> [max_mb] [ocr_mode].
Output: one JSON object on stdout:
    {"statement": {...}}                  parsed
    {"error": "<code>"}                   unsupported | parse | unreadable | scanned
    {"ocr_needed": {"pages": [...], "images": {"<i>": "<base64 png>"}}}
        some pages are scans and OCR has to happen outside (local vision model via Ollama,
        which needs a loopback socket the sandbox does not have). The host OCRs the images
        locally, fills the pages in and sends the text back as kind "txt".
No passwords, no network, no store: only the parser registry, bank parsers and local OCR.
Self-contained apart from fincore.parsers/models/money/extract/ocr, so it can be bundled
(see scripts/build_sandbox_bundle.py).
"""
from __future__ import annotations

import base64
import json
import sys

KINDS = ("pdf", "csv", "txt", "xml")
MAX_OCR_PAGES = 20
OCR_PAGE_MARK = "[[OCR_PAGES:{n}]]"  # first line of OCR'd text sent back by the host


def _ocr_warning(n: int) -> str:
    return f"{n} page(s) were scans and were read with on-device OCR; check amounts against the PDF."


def _pdf_text(payload: bytes, ocr_mode: str) -> tuple[str, int] | dict:
    from fincore.extract import pdf_pages, render_pages
    from fincore.ocr import rapidocr_available, rapidocr_page

    doc = pdf_pages(payload, [])  # already decrypted outside the sandbox
    scanned = doc.scanned[:MAX_OCR_PAGES]
    if not scanned or ocr_mode == "off":
        return doc.text, 0
    if ocr_mode in ("auto", "rapidocr") and rapidocr_available():
        images = render_pages(payload, scanned)
        for i, png in images.items():
            doc.pages[i] = rapidocr_page(png)
        return doc.text, len(images)
    if ocr_mode in ("auto", "ollama"):
        images = render_pages(payload, scanned)
        return {"ocr_needed": {"pages": doc.pages,
                               "images": {str(i): base64.b64encode(p).decode() for i, p in images.items()}}}
    return doc.text, 0


def parse_payload(payload: bytes, kind: str, ocr_mode: str = "auto") -> dict:
    from fincore.extract import decode_text
    from fincore.parsers import ParseError, UnsupportedFormat, parse_text
    from fincore.serialize import statement_to_dict

    if kind not in KINDS:
        return {"error": "unsupported"}
    ocr_pages = 0
    try:
        if kind == "pdf":
            got = _pdf_text(payload, ocr_mode)
            if isinstance(got, dict):
                return got
            text, ocr_pages = got
            if not text.strip():
                return {"error": "scanned"}
        else:
            text = decode_text(payload)
            first, _, rest = text.partition("\n")
            if first.startswith("[[OCR_PAGES:") and first.endswith("]]"):
                ocr_pages = int(first[12:-2] or 0)
                text = rest
        stmt = parse_text(text, "sandbox")
        if ocr_pages:
            stmt.warnings.append(_ocr_warning(ocr_pages))
        return {"statement": statement_to_dict(stmt)}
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


def limit_memory(max_mb: int) -> bool:
    """Cap the address space of the parser process where the OS allows it (Linux: the Docker image).

    Returns True when the cap is in place. Never raises: a platform that refuses the cap still gets the
    timeout and the network block. macOS refuses RLIMIT_AS below the process's existing virtual size
    ("ValueError: current limit exceeds maximum limit"), which crashed every local parse on Macs, so
    the cap is skipped there. Windows has no `resource` module.
    """
    if sys.platform == "darwin":
        return False
    try:
        import resource
    except ImportError:  # Windows dev machines: timeout still applies
        return False
    limit = max_mb * 1024 * 1024
    try:
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    except (ValueError, OSError):  # hard limit lower than ours, or a kernel that refuses it
        return False
    return True


def main() -> None:
    kind = sys.argv[1] if len(sys.argv) > 1 else "pdf"
    max_mb = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    ocr_mode = sys.argv[3] if len(sys.argv) > 3 else "auto"
    if max_mb:
        limit_memory(max_mb)
    deny_network()
    sys.stdout.write(json.dumps(parse_payload(sys.stdin.buffer.read(), kind, ocr_mode)))


if __name__ == "__main__":
    main()
