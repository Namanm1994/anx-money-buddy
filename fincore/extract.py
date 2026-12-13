"""Turn uploaded bytes into text: decrypt PDFs with candidate passwords, extract text.

Everything happens in memory. Passwords are tried but never returned, logged or
stored; the caller only learns whether decryption worked.

Page by page:
* pdfplumber text with duplicated "bold" characters removed (some bank PDFs draw
  bold text twice, which reads as "DDaattee").
* Lines repeated verbatim on every page (letterhead, page furniture) are kept on
  the first page only, so they cannot glue onto a wrapped narration on later pages.
  Lines that start with a date are never removed: they are transaction rows.
* Tables whose remarks cell is vertically centred on the row (ICICI: the payee name and
  "UPI/..." print ABOVE the dated line, the bank ref BELOW it) are re-ordered so each
  row's wrapped lines follow its dated line; otherwise they glue onto the previous row.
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


_ROW_DATE = re.compile(r"^\s*\d{2}[-/]\d{2}[-/]\d{2,4}\b")
_MODE_START = re.compile(r"^(UPI|NEFT|IMPS|RTGS|ACH|BIL|MMT|NFS|ATM|VIN|INF|CMS|BY|TO|CLG|EBA|NACH|POS|DCARDFEE|INT)\b[/\- ]", re.I)
_CONTINUATION = re.compile(r"^(?:\S*/\d{6,}/\S*|(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{1,12})$")  # bank/ref/id line, id tail


def _centred_rows(page) -> str | None:
    """Rebuild a page whose remarks cells are centred on the dated line (ICICI). None = layout not present."""
    lines = page.extract_text_lines()
    head = next((i for i, ln in enumerate(lines) if all(w in ln["text"].upper().split() for w in
                                                         ("DATE", "MODE", "PARTICULARS", "BALANCE"))), None)
    if head is None:
        return None
    all_words = page.extract_words()
    words = {w["text"].upper(): w for w in all_words if abs(w["top"] - lines[head]["top"]) < 3}
    if "PARTICULARS" not in words or "DEPOSITS" not in words:
        return None
    left, right = words["PARTICULARS"]["x0"] - 4, words["DEPOSITS"]["x0"]
    body, end = [], len(lines)
    for i in range(head + 1, len(lines)):
        ln = lines[i]
        if _ROW_DATE.match(ln["text"]):
            body.append(("row", ln))
        elif left <= ln["x0"] < right:
            body.append(("cell", ln))
        else:
            end = i
            break
    if not any(k == "row" for k, _ in body):
        return None
    # second pass: redistribute each run
    out_rows: list[list[str]] = []
    run: list[str] = []
    for k, ln in body:
        if k == "cell":
            run.append(ln["text"])
            continue
        if out_rows:
            cut = _split_run(run)
            out_rows[-1].extend(run[:cut])
            run = run[cut:]
        # a remark whose middle line sits level with the dated line: date + amounts first, then the lines
        # above (payee name), then that middle line; the lines below follow with the next run
        same = [w for w in all_words if abs(w["top"] - ln["top"]) < 2]
        inside = [w["text"] for w in same if w["x0"] >= left and w["x1"] <= right + 2]
        if inside and _MODE_START.match(inside[0]):
            outside = " ".join(w["text"] for w in same if not (w["x0"] >= left and w["x1"] <= right + 2))
            out_rows.append([outside] + run + [" ".join(inside)])
        else:
            out_rows.append([ln["text"]] + run)
        run = []
    if out_rows:
        out_rows[-1].extend(run)
    text_lines = [ln["text"] for ln in lines[:head + 1]] + [t for r in out_rows for t in r]
    text_lines += [ln["text"] for ln in lines[end:]] if end < len(lines) else []
    return "\n".join(text_lines)


def _split_run(run: list[str]) -> int:
    """Lines between two dated rows: how many belong to the row above (its ref / id tail)."""
    mode = next((i for i, t in enumerate(run) if _MODE_START.match(t)), None)
    if mode is None:
        cut = 0
        while cut < len(run) and _CONTINUATION.match(run[cut].strip()):
            cut += 1
        return cut
    cut = mode
    while cut > 0 and not _CONTINUATION.match(run[cut - 1].strip()):
        cut -= 1  # payee-name lines above the mode line belong to the next row
    return cut


def pdf_pages(data: bytes, passwords: list[str] | None = None) -> PdfText:
    import pdfplumber

    plain = _decrypt_pdf(data, passwords or [])
    pages: list[str] = []
    scanned: list[int] = []
    with pdfplumber.open(io.BytesIO(plain)) as pdf:
        for i, page in enumerate(pdf.pages):
            try:
                clean = page.dedupe_chars()
                text = clean.extract_text() or ""
                try:
                    text = _centred_rows(clean) or text
                except Exception:  # noqa: BLE001 - layout heuristics never block extraction
                    pass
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
