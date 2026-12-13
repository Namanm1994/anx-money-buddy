"""ingest_pdf(): the single gate every statement file passes (D20).
Local upload, hosted upload and Gmail sync all call it.

gate (type, size, page checks) -> local password helper decrypts (password never leaves
this machine) -> decrypted bytes parsed in the sandbox -> rows validated -> normalise
(reconcile, categorise, redact, store). Raw and decrypted bytes are dropped on return.
"""
from __future__ import annotations

import io

from fincore.config import Settings
from fincore.extract import PasswordRequired, _decrypt_pdf
from fincore.models import make_file_id
from fincore.pipeline import IngestResult, ingest_statement
from fincore.profile import Profile, candidate_passwords
from fincore.sandbox import OcrNeeded, ParseSandbox, SandboxParseFailed, SandboxUnavailable
from fincore.serialize import SandboxOutputError, statement_from_dict
from fincore.store import Store

MAX_PAGES = 60
_ERRORS = {
    "unsupported": "Unsupported statement format.", "parse": "Could not parse this statement.",
    "unreadable": "Could not read this file.", "timeout": "Parsing took too long.",
    "crashed": "The parser failed on this file.", "malformed": "The parser returned malformed data.",
    "scanned": "This PDF is a scan and no on-device OCR is set up (install the 'ocr' extra or run a local "
               "vision model in Ollama).",
}


class GateRejected(ValueError):
    pass


def gate(filename: str, data: bytes, max_bytes: int) -> str:
    """Return 'pdf' | 'csv' | 'txt' | 'xml' or raise GateRejected."""
    if not data:
        raise GateRejected("Empty file.")
    if len(data) > max_bytes:
        raise GateRejected(f"File larger than {max_bytes // (1024 * 1024)} MB.")
    name = (filename or "").lower()
    if data[:5] == b"%PDF-":
        if not name.endswith(".pdf") and "." in name:
            raise GateRejected("File extension does not match its content.")
        return "pdf"
    if name.endswith(".pdf"):
        raise GateRejected("Not a valid PDF.")
    if name.endswith((".csv", ".txt", ".xml", ".sta", ".mt940")):
        if b"\x00" in data[:4096]:
            raise GateRejected("Binary content in a text file.")
        if name.endswith(".xml"):
            return "xml"
        return "csv" if name.endswith(".csv") else "txt"
    raise GateRejected("Only PDF, CSV, TXT, CAMT .xml and MT940 statements are supported.")


def ocr_on_host(req: OcrNeeded, settings: Settings) -> str:
    """OCR scanned pages with the local vision model (loopback only) and return the full text,
    prefixed with the page-count marker the sandbox worker turns into a warning."""
    from fincore import ocr
    from fincore.sandbox_worker import OCR_PAGE_MARK
    if settings.ocr_mode not in ("auto", "ollama") or not ocr.ollama_reachable(settings.ocr_vlm_url,
                                                                                settings.ocr_vlm_model):
        raise SandboxParseFailed("scanned")
    pages = list(req.pages)
    for i, png in sorted(req.images.items()):
        try:
            pages[i] = ocr.ollama_page(png, settings.ocr_vlm_url, settings.ocr_vlm_model)
        except ocr.OcrUnavailable as exc:
            raise SandboxParseFailed("scanned") from exc
    return OCR_PAGE_MARK.format(n=len(req.images)) + "\n" + "\n".join(pages)


def _check_pages(plain_pdf: bytes) -> None:
    from pypdf import PdfReader
    if len(PdfReader(io.BytesIO(plain_pdf)).pages) > MAX_PAGES:
        raise GateRejected(f"PDF has more than {MAX_PAGES} pages.")


def ingest_pdf(store: Store, filename: str, data: bytes, profile: Profile, sandbox: ParseSandbox,
               settings: Settings, source: str = "upload", institution_hint: str | None = None) -> IngestResult:
    file_id = make_file_id(data)
    try:
        kind = gate(filename, data, settings.max_upload_mb * 1024 * 1024)
        payload = data
        if kind == "pdf":
            payload = _decrypt_pdf(data, candidate_passwords(profile, institution_hint))  # local only
            _check_pages(payload)
        try:
            parsed = sandbox.parse(payload, kind)
        except OcrNeeded as req:  # scanned pages: OCR here with a local model, parse the text in the sandbox
            parsed = sandbox.parse(ocr_on_host(req, settings).encode("utf-8"), "txt")
        stmt = statement_from_dict(parsed, file_id)
        del payload
        stmt.source = source
        if institution_hint and stmt.institution == "Bank (India)":  # generic reader: the Gmail sender names the bank
            stmt.institution = institution_hint
        return ingest_statement(store, stmt, profile)
    except GateRejected as exc:
        return IngestResult(file_id=file_id, status="error", error=str(exc))
    except PasswordRequired:
        msg = ("This PDF is password-protected. Upload an unlocked copy (download it again without a password, "
               "or print it to PDF)." if settings.is_hosted else
               "Encrypted PDF: none of the password patterns in your local profile opened it.")
        return IngestResult(file_id=file_id, status="error", error=msg)
    except SandboxUnavailable as exc:
        return IngestResult(file_id=file_id, status="error", error=str(exc))
    except SandboxParseFailed as exc:
        return IngestResult(file_id=file_id, status="error", error=_ERRORS.get(exc.code, "Could not parse this statement."))
    except SandboxOutputError:
        return IngestResult(file_id=file_id, status="error", error=_ERRORS["malformed"])
    except Exception:  # noqa: BLE001 - never leak file contents in errors
        return IngestResult(file_id=file_id, status="error", error="Unexpected error while reading this file.")
