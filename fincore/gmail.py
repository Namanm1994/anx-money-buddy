"""Gmail statement ingest (Should, local only). Coded against the real Gmail API
(gmail.readonly); tests use a mocked service object.

Flow (status.md 2b): OAuth once (browser, Testing mode) -> fixed query built from
the LOCAL sender allowlist (the LLM never writes it) -> list PDF attachments,
skipping message ids already processed -> UI confirms the file list -> download ->
decrypt with local password patterns -> parse, categorise, redact, store -> drop bytes.
Returns redacted per-file summaries only; never passwords (F6).
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from fincore.pipeline import IngestResult, ingest_statement
from fincore.profile import Profile
from fincore.sandbox import ParseSandbox
from fincore.store import Store

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
_SENDER = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


class GmailNotConfigured(RuntimeError):
    pass


def build_query(senders: list[str], since: date) -> str:
    valid = [s for s in senders if _SENDER.match(s)]
    if not valid:
        raise GmailNotConfigured("No valid statement sender addresses in the local profile ([gmail] senders).")
    return f"from:({' OR '.join(valid)}) has:attachment filename:pdf after:{since.strftime('%Y/%m/%d')}"


def get_service(credentials_path: Path, token_path: Path, interactive: bool = True) -> Any:
    """Load token.json, refresh it, or run the one-time browser consent."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as exc:  # pragma: no cover
        raise GmailNotConfigured("Install the optional 'gmail' extra: pip install .[gmail]") from exc
    creds = None
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception:  # noqa: BLE001 - Testing-mode tokens expire after 7 days
            creds = None
    if not creds or not creds.valid:
        if not interactive:
            raise GmailNotConfigured("Gmail is not connected yet.")
        if not credentials_path.exists():
            raise GmailNotConfigured("credentials.json is missing (see README: Gmail setup).")
        flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), SCOPES)
        creds = flow.run_local_server(port=0, open_browser=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


@dataclass
class Candidate:
    message_id: str
    sender: str
    date: str
    attachments: list[dict] = field(default_factory=list)  # {attachment_id, filename, size}

    def public(self) -> dict:
        # sender is an institution address from the allowlist; filenames can carry names, so only extension + size
        return {"message_id": self.message_id, "sender": self.sender, "date": self.date,
                "files": [{"name": f"statement-{i + 1}.pdf", "size": a["size"]} for i, a in enumerate(self.attachments)]}


def _header(headers: list[dict], name: str) -> str:
    return next((h["value"] for h in headers if h.get("name", "").lower() == name.lower()), "")


def _pdf_parts(payload: dict) -> list[dict]:
    out = []
    stack = [payload]
    while stack:
        part = stack.pop()
        stack.extend(part.get("parts") or [])
        name = part.get("filename") or ""
        body = part.get("body") or {}
        if name.lower().endswith(".pdf") and body.get("attachmentId"):
            out.append({"attachment_id": body["attachmentId"], "filename": name, "size": body.get("size", 0)})
    return out


def list_candidates(service: Any, query: str, store: Store, max_messages: int = 50) -> list[Candidate]:
    users = service.users()
    resp = users.messages().list(userId="me", q=query, maxResults=max_messages).execute()
    out = []
    for m in resp.get("messages", []):
        if store.seen_message(m["id"]):
            continue
        msg = users.messages().get(userId="me", id=m["id"], format="full").execute()
        payload = msg.get("payload", {})
        sender = re.sub(r".*<([^>]+)>.*", r"\1", _header(payload.get("headers", []), "From"))
        atts = _pdf_parts(payload)
        if atts:
            out.append(Candidate(m["id"], sender, _header(payload.get("headers", []), "Date"), atts))
    return out


def download(service: Any, message_id: str, attachment_id: str) -> bytes:
    att = service.users().messages().attachments().get(userId="me", messageId=message_id, id=attachment_id).execute()
    return base64.urlsafe_b64decode(att["data"])


def sync(service: Any, store: Store, profile: Profile, sandbox: ParseSandbox, since: date,
         dry_run: bool = True, confirm_ids: list[str] | None = None,
         institution_by_sender: dict[str, str] | None = None) -> dict:
    """dry_run=True lists what would be imported (UI confirm). Otherwise imports the confirmed messages."""
    query = build_query(profile.gmail_senders, since)
    candidates = list_candidates(service, query, store)
    if dry_run:
        return {"dry_run": True, "candidates": [c.public() for c in candidates]}
    chosen = [c for c in candidates if confirm_ids is None or c.message_id in set(confirm_ids)]
    results: list[dict] = []
    for c in chosen:
        hint = (institution_by_sender or {}).get(c.sender)
        all_ok = True
        for i, a in enumerate(c.attachments):
            data = download(service, c.message_id, a["attachment_id"])
            try:
                stmt = sandbox.parse(a["filename"], data, profile, hint)
                stmt.source = "gmail"
                res = ingest_statement(store, stmt, profile)
            except Exception as exc:  # noqa: BLE001
                from fincore.pipeline import _safe_error
                res = IngestResult(file_id="", status="error", error=_safe_error(exc))
                all_ok = False
            finally:
                del data  # raw PDF dropped right after parse
            results.append(res.to_dict() | {"message_id": c.message_id, "file": f"statement-{i + 1}.pdf"})
        if all_ok:
            store.mark_seen(c.message_id)
    return {"dry_run": False, "results": results}
