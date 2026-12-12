# Needs Naman (code is scaffolded around each item; nothing here blocks the build)

| Area | What | Where it plugs in |
|---|---|---|
| Repo | Public GitHub repo name; then `git remote add origin … && git push -u origin main` | rename = `APP_NAME` + `pyproject` name only |
| Product name | Final name | `.env` `APP_NAME` or `fincore/config.py` `DEFAULT_APP_NAME` |
| LLM | Provider + model (P4/P5), API key with $25 cap | `.env`: `LLM_PROVIDER=openai_compat`, `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` |
| LLM | Run the 10 scripted questions on the chosen model, check call counts | `fincore/agent.py` caps; `tests/test_agent.py` has the harness with the fake brain |
| Gmail | GCP project, OAuth Desktop client → `credentials.json`, bank sender addresses | repo root + `profile.local.toml` `[gmail] senders` |
| Passwords | Profile values + per-bank password templates | `profile.local.toml` (copy `profile.example.toml`) |
| Parsing (P3) | Pick first 2 bank formats; share 3-5 statements with hand-checked totals (P9) | add a `StatementParser` in `fincore/parsers/` and `register()` it |
| CAS | Download CAS PDF; install `.[cas]` | `fincore/parsers/cas.py` (mapping done, unit-tested) |
| Data (P8) | Synthetic dataset decisions (accounts, months, planted problems) | `fincore/sample_data.py` is a working stub (6 months, 2 accounts, planted issues) |
| Privacy (D15/N3) | Full PII list + leak test on real data; third-party names in narrations | `fincore/redact.py`, `tests/test_redaction_guard.py` |
| Sandcovery (Must, D20) | API key, base URL and API docs (no public docs found); confirm it can run Python + pdfplumber with the bundle | `.env` `SANDCOVERY_*`; `fincore/sandbox.py` `SandcoverySandbox.parse`; bundle from `scripts/build_sandbox_bundle.py` |
| Sandbox fallback | Approve or reject a local-subprocess fallback for production (built as dev/test only, not default) | `PARSE_SANDBOX=local_subprocess` |
| Hosting | BoxLite account (fallback HF Space/Render) | `Dockerfile` (DEPLOY_MODE=hosted) |
| UI | Approve V1-V5 look, landing copy, accent colour | `web/src/index.css` `--primary`; `web/src/views/Landing.tsx` |
| Demo | 3 video questions (P10); Wellknown listing (N9) | fake brain already answers the 3 default questions |
