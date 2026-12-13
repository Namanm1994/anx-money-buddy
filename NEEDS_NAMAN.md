# Needs Naman (code is scaffolded around each item; nothing here blocks the build)

| Area | What | Where it plugs in |
|---|---|---|
| Repo | Public GitHub repo name; then `git remote add origin … && git push -u origin main` | rename = `APP_NAME` + `pyproject` name only |
| Product name | Final name | `.env` `APP_NAME` or `fincore/config.py` `DEFAULT_APP_NAME` |
| LLM | Provider + model (P4/P5), API key with a $2 credit limit (set on the key in the OpenRouter dashboard; the app's per-day request caps are a second layer) | `.env`: `LLM_PROVIDER=openai_compat`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` |
| LLM pool (D23) | Up to 5 keys, one account per provider (OpenRouter $10 credits done: 1,000 free requests/day) | `.env`: `LLM_PROVIDER=pool`, `LLM_ROUTES` + each route's key env var (example in `.env.example`) |
| LLM | Qualify each route: the 10 scripted questions must all come back "ok" | `python scripts/check_llm_routes.py` (uses real requests) |
| Gmail | GCP project, OAuth Desktop client → `credentials.json`, bank sender addresses | repo root + `profile.local.toml` `[gmail] senders` |
| Passwords | Profile values + per-bank password templates | `profile.local.toml` (copy `profile.example.toml`) |
| Parsing (P3) | Pick first 2 bank formats; share 3-5 statements with hand-checked totals (P9) | add a `StatementParser` in `fincore/parsers/` and `register()` it |
| Parsing samples | One redacted page of each ICICI/HDFC statement (and any European bank export) to tune the parsers built from published layouts | `tests/test_indian_banks.py`, `tests/test_european_banks.py` fixtures |
| OCR | `pip install ".[ocr]"` for scanned PDFs (RapidOCR, local); optional `OCR_MODE=ollama` uses a local vision model | `.env` `OCR_*`; `fincore/ocr.py` |
| CAS | Download CAS PDF; install `.[cas]` | `fincore/parsers/cas.py` (mapping done, unit-tested) |
| Data (P8) | Synthetic dataset decisions (accounts, months, planted problems) | `fincore/sample_data.py` is a working stub (6 months, 2 accounts, planted issues) |
| Privacy (D15/N3) | Full PII list + leak test on real data; third-party names in narrations | `fincore/redact.py`, `tests/test_redaction_guard.py` |
| Sandcovery (Must, D20) | API key, base URL and API docs (no public docs found); confirm it can run Python + pdfplumber with the bundle | `.env` `SANDCOVERY_*`; `fincore/sandbox.py` `SandcoverySandbox.parse`; bundle from `scripts/build_sandbox_bundle.py` |
| Sandcovery smoke test (D22) | Run it once the key is in; tripwire Dec 12 15:00 CET → switch default to local-subprocess | `python scripts/sandbox_smoke.py --mode remote`; flip with `SANDBOX_MODE=local-subprocess` |
| Encrypted PDFs on hosted (R-A6) | Ask for the password once (never stored) or reject. Today: rejected with "Encrypted PDF…" | `fincore/ingest_gate.py` |
| Hosting | BoxLite account (fallback HF Space/Render) | `Dockerfile` (DEPLOY_MODE=hosted) |
| UI | Approve V1-V5 look, landing copy, accent colour | `web/src/index.css` `--primary`; `web/src/views/Landing.tsx` |
| Demo | 3 video questions (P10); Wellknown listing (N9) | fake brain already answers the 3 default questions |
