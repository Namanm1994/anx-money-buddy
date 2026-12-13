"""Check parsing + redaction on your own statement files, locally, with no LLM call.

    python scripts/try_statement.py path/to/statement.pdf [more files...] [--text] [--rows 20]

Runs the same path as an upload: gate -> local decrypt (passwords from profile.local.toml) ->
parse in the local sandbox process (OCR for scanned pages) -> reconcile -> categorise -> redact,
into a throwaway in-memory store. Prints, per file: detected bank format, account, period,
currency, reconciliation, warnings, then rows as the parser read them next to the redacted
text that is stored and that an LLM would see.

Everything stays on this machine and is printed to your terminal only. Nothing is written to disk.
--text also prints the raw extracted text, useful to send a masked sample when a bank layout is wrong.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fincore.config import Settings  # noqa: E402
from fincore.extract import _decrypt_pdf, pdf_pages  # noqa: E402
from fincore.ingest_gate import gate, ingest_pdf  # noqa: E402
from fincore.profile import candidate_passwords, load_profile  # noqa: E402
from fincore.sandbox import LocalSubprocessSandbox, OcrNeeded, SandboxParseFailed  # noqa: E402
from fincore.serialize import statement_from_dict  # noqa: E402
from fincore.store import Store  # noqa: E402


def _all_passwords(profile) -> list[str]:
    """Every bank's templates from the profile, not just the default ones (the script has no bank hint)."""
    out: list[str] = []
    for inst in [None] + list(profile.password_templates):
        for c in candidate_passwords(profile, inst):
            if c not in out:
                out.append(c)
    return out


def _hint(name: str, profile) -> str | None:
    """Pick the profile's bank whose templates open the file; the gate then tries those first."""
    return next(iter(profile.password_templates), None) if profile.password_templates else None


def _profile_summary(profile) -> str:
    from fincore.profile import _variables
    filled = [k for k, v in _variables(profile).items() if v]
    return f"profile fields present: {', '.join(filled) or 'none'}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--rows", type=int, default=20)
    ap.add_argument("--text", action="store_true", help="also print the extracted text (local terminal only)")
    ap.add_argument("--ocr", default=None, choices=["auto", "rapidocr", "ollama", "off"])
    args = ap.parse_args()
    settings = Settings()
    if args.ocr:
        settings = settings.model_copy(update={"ocr_mode": args.ocr})
    profile = load_profile(settings.profile_path)
    print(f"profile: {settings.profile_path} ({'found' if settings.profile_path.exists() else 'missing: encrypted PDFs will fail'})"
          f", OCR mode: {settings.ocr_mode}")
    print(_profile_summary(profile))
    store = Store()
    sandbox = LocalSubprocessSandbox(ocr_mode=settings.ocr_mode)
    for name in args.files:
        path = Path(name)
        data = path.read_bytes()
        print("\n" + "=" * 100 + f"\n{path.name}")
        # 1) raw rows exactly as the parser returns them (before redaction)
        raw = None
        try:
            kind = gate(path.name, data, settings.max_upload_mb * 1024 * 1024)
            payload = _decrypt_pdf(data, _all_passwords(profile)) if kind == "pdf" else data
            if kind == "pdf":
                doc = pdf_pages(payload)
                print(f"pages: {len(doc.pages)}, scanned (no text layer): {doc.scanned or 'none'}")
                if args.text:
                    print("-" * 40 + " extracted text " + "-" * 40 + "\n" + doc.text + "\n" + "-" * 96)
            try:
                raw = statement_from_dict(sandbox.parse(payload, kind), "raw")
            except OcrNeeded:
                print("scanned pages need the Ollama path; see the upload result below")
        except SandboxParseFailed as exc:
            print(f"parser: {exc.code}")
        except Exception as exc:  # noqa: BLE001
            print(f"could not open: {type(exc).__name__}: {exc}")
        # 2) the real upload path into a throwaway store (redacted, categorised)
        res = ingest_pdf(store, path.name, data, profile, sandbox, settings,
                         institution_hint=_hint(path.name, profile))
        if res.status == "error":
            print(f"RESULT: error: {res.error}")
            continue
        stmts = [s for s in store.statements() if s["file_id"] == res.file_id]
        cur = stmts[0]["currency"] if stmts else "?"
        print(f"RESULT: {res.status} | format {res.format_id} | account {res.account_id} | {res.period} | "
              f"currency {cur} | {res.transactions} rows | reconciled: {res.reconciled}"
              + (f" (gap {res.gap})" if res.reconciled is False else ""))
        if stmts and stmts[0].get("due_date"):
            s = stmts[0]
            print(f"card: due {s['due_date']}, total due {s['closing']}, minimum {s['min_due']}, limit {s['credit_limit']}")
        for w in res.warnings:
            print(f"  warning: {w}")
        stored = [t for t in store.transactions() if t.file_id == res.file_id]
        print(f"\n{'date':<11}{'dir':<7}{'amount':>14}  {'category':<20}{'parsed (raw, local only)':<46}stored / LLM sees (redacted)")
        # pair each stored row with its parsed row by date, amount and direction (the store orders
        # same-day rows by id, not by statement order, so pairing by position would mix them up)
        pool = list(raw.transactions) if raw else []

        def _match(t):
            r = next((r for r in pool if (r.date, r.amount, r.direction) == (t.date, t.amount, t.direction)), None)
            if r is not None:
                pool.remove(r)
            return r

        for t in stored[: args.rows]:
            r = _match(t)
            raw_desc = (r.description if r else "")[:44]
            print(f"{t.date.isoformat():<11}{t.direction:<7}{t.amount:>14}  {t.category[:19]:<20}{raw_desc:<46}{t.description[:60]}")
        if len(stored) > args.rows:
            print(f"... {len(stored) - args.rows} more rows (use --rows)")


if __name__ == "__main__":
    main()
