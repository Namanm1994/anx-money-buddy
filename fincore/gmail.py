"""Gmail statement ingest (Should, local only). Coded against the real Gmail API
(gmail.readonly); tests use a mocked service object.

Flow (status.md 2b): OAuth once (browser, Testing mode) -> fixed query built from
the sender allowlist (built-in bank domains, or [gmail] senders in the local profile
as an override; the LLM never writes it) -> From re-checked against the allowlist -> list PDF attachments,
skipping message ids already processed -> UI confirms the file list -> download ->
decrypt with local password patterns -> parse, categorise, redact, store -> drop bytes.
Returns redacted per-file summaries only; never passwords (F6).
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass, field
from datetime import datetime, date
from pathlib import Path
from typing import Any

from fincore.config import Settings
from fincore.ingest_gate import _ERRORS, ingest_pdf
from fincore.profile import Profile
from fincore.sandbox import ParseSandbox
from fincore.store import Store

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
# an address (statements@bank.com) or a bare domain (bank.com); nothing else reaches the query
_SENDER = re.compile(r"^(?:[A-Za-z0-9._%+-]+@)?[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")

# Statement senders of the supported banks -> institution name (the key of [passwords] templates).
# A bare domain also covers its subdomains (alerts.icicibank.com). Indian banks are moving to the
# RBI's .bank.in domains, so both are listed. Checked on a real mailbox: icicibank.com, icici.bank.in,
# unionbankofindia.com, ubi.bank.in. [gmail] senders in the local profile overrides this list.
DEFAULT_SENDERS: dict[str, str] = {
    "icicibank.com": "ICICI Bank", "icici.bank.in": "ICICI Bank",
    "hdfcbank.net": "HDFC Bank", "hdfcbank.com": "HDFC Bank", "hdfc.bank.in": "HDFC Bank",
    "axisbank.com": "Axis Bank", "axis.bank.in": "Axis Bank",
    "sbi.co.in": "SBI", "sbi.bank.in": "SBI", "sbicard.com": "SBI",
    "kotak.com": "Kotak Mahindra Bank", "kotak.bank.in": "Kotak Mahindra Bank",
    "idfcfirstbank.com": "IDFC FIRST Bank", "idfcfirst.bank.in": "IDFC FIRST Bank",
    "yesbank.in": "YES BANK", "yes.bank.in": "YES BANK",
    "bankofbaroda.com": "Bank of Baroda", "bankofbaroda.bank.in": "Bank of Baroda",
    "pnb.co.in": "Punjab National Bank", "pnb.bank.in": "Punjab National Bank",
    "unionbankofindia.com": "Union Bank of India", "ubi.bank.in": "Union Bank of India",
}


# Default look-back for a sync; older statements are one click away in the UI's picker (1 year / 2 years).
# UI, API and MCP all use these.
DEFAULT_LOOKBACK_DAYS = 90  # Naman's choice (2026-12-13); the UI offers up to 2 years
MAX_LOOKBACK_DAYS = 730


class GmailNotConfigured(RuntimeError):
    pass


def allowed_senders(profile: Profile) -> list[str]:
    """The profile's valid [gmail] senders if it lists any, else the built-in bank domains."""
    own = [s.strip().lower() for s in profile.gmail_senders if _SENDER.match(s.strip())]
    return own or list(DEFAULT_SENDERS)


def sender_allowed(address: str, allowlist: list[str]) -> bool:
    addr = address.strip().lower()
    domain = addr.rpartition("@")[2]
    for entry in allowlist:
        if "@" in entry:
            if addr == entry:
                return True
        elif domain == entry or domain.endswith("." + entry):
            return True
    return False


def institution_for(address: str, overrides: dict[str, str] | None = None) -> str | None:
    """Bank of a statement sender, so that bank's password templates are tried first."""
    addr = address.strip().lower()
    if overrides and addr in overrides:
        return overrides[addr]
    domain = addr.rpartition("@")[2]
    return next((inst for d, inst in DEFAULT_SENDERS.items() if domain == d or domain.endswith("." + d)), None)


def build_query(senders: list[str], since: date) -> str:
    valid = [s.strip() for s in senders if _SENDER.match(s.strip())]
    if not valid:
        raise GmailNotConfigured("No valid statement senders to search for.")
    return (f"from:({' OR '.join(valid)}) subject:(statement) has:attachment filename:pdf "
            f"after:{since.strftime('%Y/%m/%d')}")


def archive_token(token_path: Path) -> Path | None:
    """Set the saved Google sign-in aside (renamed, never deleted) so the next connect asks for an account."""
    if not token_path.exists():
        return None
    target = token_path.with_name(f"{token_path.stem}.{datetime.now():%Y%m%d-%H%M%S}.bak{token_path.suffix}")
    token_path.rename(target)
    return target


def get_service(credentials_path: Path, token_path: Path, interactive: bool = True,
                choose_account: bool = False) -> Any:
    """Load token.json, refresh it, or run the one-time browser consent.

    choose_account=True sets the saved sign-in aside and opens Google's account picker."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as exc:  # pragma: no cover
        raise GmailNotConfigured("Install the optional 'gmail' extra: pip install .[gmail]") from exc
    creds = None
    if choose_account and interactive:
        archive_token(token_path)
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
        creds = flow.run_local_server(port=0, open_browser=True, prompt="select_account")  # always show the picker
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


def list_candidates(service: Any, query: str, store: Store, max_messages: int = 50,
                    allowlist: list[str] | None = None) -> list[Candidate]:
    """Messages to offer. A message whose From is not on the allowlist (Gmail's from: also matches
    display names) or that has no PDF is marked seen, so it is not fetched again on every sync."""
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
        if allowlist is not None and not sender_allowed(sender, allowlist) or not atts:
            store.mark_seen(m["id"])
            continue
        out.append(Candidate(m["id"], sender, _header(payload.get("headers", []), "Date"), atts))
    return out


def download(service: Any, message_id: str, attachment_id: str) -> bytes:
    att = service.users().messages().attachments().get(userId="me", messageId=message_id, id=attachment_id).execute()
    return base64.urlsafe_b64decode(att["data"])


def sync(service: Any, store: Store, profile: Profile, sandbox: ParseSandbox, settings: Settings, since: date,
         dry_run: bool = True, confirm_ids: list[str] | None = None,
         institution_by_sender: dict[str, str] | None = None) -> dict:
    """dry_run=True lists what would be imported (UI confirm). Otherwise imports the confirmed messages."""
    allowlist = allowed_senders(profile)
    query = build_query(allowlist, since)
    candidates = list_candidates(service, query, store, allowlist=allowlist)
    if dry_run:
        try:  # shown locally so the user can tell which mailbox was read; never sent to an LLM
            account = service.users().getProfile(userId="me").execute().get("emailAddress", "")
        except Exception:  # noqa: BLE001
            account = ""
        return {"dry_run": True, "account": account, "candidates": [c.public() for c in candidates]}
    chosen = [c for c in candidates if confirm_ids is None or c.message_id in set(confirm_ids)]
    results: list[dict] = []
    with sandbox.batch():  # one remote sandbox per sync
        for c in chosen:
            hint = institution_for(c.sender, institution_by_sender)
            all_ok = True
            for i, a in enumerate(c.attachments):
                data = download(service, c.message_id, a["attachment_id"])
                res = ingest_pdf(store, a["filename"], data, profile, sandbox, settings, source="gmail",
                                 institution_hint=hint)  # same D20 gate as uploads
                del data  # raw PDF dropped right after parse
                # an unsupported format will not parse next time either: count it as handled
                if res.status == "error" and res.error != _ERRORS["unsupported"]:
                    all_ok = False
                results.append(res.to_dict() | {"message_id": c.message_id, "file": f"statement-{i + 1}.pdf"})
            if all_ok:
                store.mark_seen(c.message_id)
    return {"dry_run": False, "results": results}
