"""Turn uploaded bytes into text: decrypt PDFs with candidate passwords, extract text.

Everything happens in memory. Passwords are tried but never returned, logged or
stored; the caller only learns whether decryption worked.
"""
from __future__ import annotations

import io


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


def pdf_to_text(data: bytes, passwords: list[str] | None = None) -> str:
    import pdfplumber

    plain = _decrypt_pdf(data, passwords or [])
    with pdfplumber.open(io.BytesIO(plain)) as pdf:
        return "\n".join((page.extract_text() or "") for page in pdf.pages)


def bytes_to_text(data: bytes, filename: str, passwords: list[str] | None = None) -> str:
    name = filename.lower()
    if name.endswith(".pdf") or data[:5] == b"%PDF-":
        return pdf_to_text(data, passwords)
    if name.endswith((".csv", ".txt")):
        return data.decode("utf-8-sig", errors="replace")
    raise ValueError("only PDF, CSV and TXT statements are supported")
