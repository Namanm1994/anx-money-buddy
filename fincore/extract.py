"""Turn uploaded bytes into text: decrypt PDFs with candidate passwords, extract text.

Everything happens in memory. Passwords are tried but never returned, logged or
stored; the caller only learns whether decryption worked.

Page by page:
* pdfplumber text with duplicated "bold" characters removed (some bank PDFs draw
  bold text twice, which reads as "DDaattee").
* Lines repeated verbatim on every page (letterhead, page furniture) are kept on
  the first page only, so they cannot glue onto a wrapped narration on later pages.
  Lines that start with a date are never removed: they are transaction rows.
* Pages with (almost) no text layer are scans. They are reported in `PdfText.scanned`
  so the OCR fallback (fincore.ocr) can read them, locally only.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import logging

logging.getLogger("pypdf").setLevel(logging.ERROR)  # "/Perms verify failed" on AES-256 bank PDFs is harmless noise

MIN_TEXT_CHARS = 25  # fewer non-space characters than this on a page = treat as a scan
_DATE_LED = re.compile(r"^\s*(?:\d{1,4}\s+)?\d{1,2}[/\-. ]\s?(?:\d{1,2}|[A-Za-z]{3,9})[/\-. ]")


class PasswordRequired(ValueError):
    """The PDF is encrypted and none of the candidate passwords opened it."""


def _decrypt_pdf(data: bytes, passwords: list[str]) -> bytes:
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(io.BytesIO(data))
    if not reader.is_encrypted:
        return data
    for candidate in [""] + passwords:
        try:
            if reader.decrypt(candidate):
                writer = PdfWriter()
                for page in reader.pages:
                    writer.add_page(page)
                buf = io.BytesIO()
                writer.write(buf)
                return buf.getvalue()
        except Exception:  # noqa: BLE001 - wrong password formats raise varied errors
            continue
    raise PasswordRequired("could not open encrypted PDF with the configured password patterns")


@dataclass
class PdfText:
    pages: list[str]
    scanned: list[int] = field(default_factory=list)  # page indexes with no usable text layer

    @property
    def text(self) -> str:
        return "\n".join(self.pages)


def strip_repeated_lines(pages: list[str]) -> list[str]:
    """Drop lines that appear on every page from page 2 onward (3+ pages only, exact match)."""
    texts = [p for p in pages if p.strip()]
    if len(texts) < 3:
        return pages
    sets = [{ln.strip() for ln in p.splitlines() if ln.strip()} for p in texts]
    common = set.intersection(*sets)
    common = {ln for ln in common if not _DATE_LED.match(ln)}
    if not common:
        return pages
    out = [pages[0]]
    for p in pages[1:]:
        out.append("\n".join(ln for ln in p.splitlines() if ln.strip() not in common))
    return out


def pdf_pages(data: bytes, passwords: list[str] | None = None) -> PdfText:
    import pdfplumber

    plain = _decrypt_pdf(data, passwords or [])
    pages: list[str] = []
    scanned: list[int] = []
    with pdfplumber.open(io.BytesIO(plain)) as pdf:
        for i, page in enumerate(pdf.pages):
            try:
                text = page.dedupe_chars().extract_text() or ""
            except Exception:  # noqa: BLE001 - odd fonts: fall back to the plain extractor
                text = page.extract_text() or ""
            if len(re.sub(r"\s", "", text)) < MIN_TEXT_CHARS:
                scanned.append(i)
            pages.append(text)
    return PdfText(pages=strip_repeated_lines(pages), scanned=scanned)


def pdf_to_text(data: bytes, passwords: list[str] | None = None) -> str:
    return pdf_pages(data, passwords).text


def render_pages(plain_pdf: bytes, indexes: list[int], scale: float = 2.0) -> dict[int, bytes]:
    """PNG bytes for the given (0-based) pages of an already-decrypted PDF. ~144 dpi by default."""
    import pypdfium2 as pdfium

    out: dict[int, bytes] = {}
    doc = pdfium.PdfDocument(plain_pdf)
    try:
        for i in indexes:
            if 0 <= i < len(doc):
                img = doc[i].render(scale=scale).to_pil()
                buf = io.BytesIO()
                img.convert("RGB").save(buf, format="PNG")
                out[i] = buf.getvalue()
    finally:
        doc.close()
    return out


def bytes_to_text(data: bytes, filename: str, passwords: list[str] | None = None) -> str:
    name = filename.lower()
    if name.endswith(".pdf") or data[:5] == b"%PDF-":
        return pdf_to_text(data, passwords)
    if name.endswith((".csv", ".txt", ".xml", ".sta", ".mt940")):
        return decode_text(data)
    raise ValueError("only PDF, CSV, TXT, CAMT XML and MT940 statements are supported")


def decode_text(data: bytes) -> str:
    """UTF-8 first; European bank CSV exports are often Windows-1252 / Latin-1."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")
