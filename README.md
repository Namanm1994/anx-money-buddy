# anx-money-buddy

> The product name lives in one place: `APP_NAME` (env) / `DEFAULT_APP_NAME` in `fincore/config.py`.
> The UI, API title and MCP server name all read it from there. The Python package is the neutral `fincore`.

Drop in bank and card statements; get exact numbers on where money goes, which subscriptions overlap, and
how much more could be saved and invested. The LLM never sees personal details and never does math.

**Not financial advice.** Figures are computed from your statements; suggestions are options, not
recommendations from a licensed adviser.

## How it works

```
React UI ──REST /api/*──┐                         ┌── MCP stdio (Claude Desktop)
                        ├── fincore (core lib) ───┤
MCP clients ──/mcp──────┘   parse → categorise →  └── generate_savings_report / chat (our LLM call)
                            redact → store (SQLite) → read-only tools → facts {id, value, display}
```

- **Ingest (D20):** every file (upload, hosted upload, Gmail) goes through one gate, `ingest_pdf()`
  (`fincore/ingest_gate.py`): type/size/page checks → decrypt locally with your password patterns (passwords
  never leave the machine) → decrypted bytes parsed **inside the Sandcovery sandbox** by the parser registry
  (`fincore/parsers/`, packaged by `scripts/build_sandbox_bundle.py`) → returned rows re-validated → reconcile
  (per-kind formula; failures stay in totals with a red badge) → categorise on raw text → redact → store.
- **Supported statements:**
  - **India (9 banks, savings + credit card PDFs):** ICICI and HDFC (tested on real statements); SBI, Axis, Kotak,
    IDFC FIRST, YES BANK, Bank of Baroda and PNB (new); any other Indian bank through a generic table reader.
    The bank is read from the letterhead above the transaction table, not from UPI notes in the rows.
  - **Europe (13 banks):** Deutsche Bank, ING (DE/NL), Commerzbank, BNP Paribas, Santander (ES), N26, Revolut
    (CSV; German bank PDFs too); Sparkasse, Rabobank, Société Générale, Barclays and Monzo (CSV) and ABN AMRO
    (TXT) (new). Plus any bank's CAMT.053 XML or MT940 file, and any CSV whose columns can be found by name
    (EN/DE/FR/ES/NL/IT).
  - Banks marked new are built from published layouts and tested on synthetic files only; their imports carry a
    "not yet tested on a real statement" warning. Send redacted real samples to tune them. Parsers that
  read balances use the running balance to choose each row's direction and amount, and the printed summary
  totals are cross-checked; any mismatch shows as a warning, never a silent guess.
- **Scanned PDFs (OCR fallback):** pages with no text layer are read **on this machine only**: RapidOCR inside
  the sandbox (`pip install ".[ocr]"`), or a local vision model in Ollama (`OCR_MODE=ollama`, loopback URL
  enforced). Statement images are never sent to a hosted model. OCR'd files carry a warning and still go
  through reconciliation, which catches misread digits.
- **Money rules (D2):** `Decimal` amount + direction. Card bill payments are `liability_payment`, not spend.
  Matched refunds net against their merchant; cashback is income; reversals pair and drop.
- **Privacy:** regex + positional UPI redaction with typed per-session tokens (`[PERSON_1]`, `[UPI_2]`, `[REF]`),
  then an outbound guard that scans every string before any LLM call. A block sends nothing and the UI
  names the PII type (never the value). "What the LLM saw" shows every call of the turn.
- **Numbers:** tools return `{id, value, display}`. The LLM writes `{f3}`; code substitutes the exact display
  string. Any raw number it types fails validation → one retry → exact facts shown instead.
- **Agent (D19):** after the fixed ingest pipeline, the in-app agent is an MCP client of our own server (in-process):
  the public tools plus app-only `render_chart`, `generate_savings_report`, `sync_gmail_statements` (list only).
  It runs one overview turn after ingest (summary, charts, three suggested questions). `render_chart` takes fact ids
  from the current turn, so charts can only show exact computed values. The static dashboard is the instant home
  and the fallback.
- **Plan (D24):** the first LLM call of each turn also writes a one-line plan (words only, no numbers) next to
  its first tool calls; no extra call. It shows as "Plan:" above the answer and in "What the LLM saw".
- **Chat caps:** 3 tool rounds, 8 tool calls, 6 LLM calls, 45 s. Facts are per turn. The overview turn counts too.
- **Categorise fallback (D6):** rules first; leftover unique merchant names (redacted, digits and person tokens
  removed) go to the LLM in one batched, guarded call; answers are cached as rules and marked AI-suggested.
- **Names:** the LLM only ever sees `[PERSON_n]` tokens; answers put the real names back on your screen only.
- **LLM provider pool (D23):** up to ~5 OpenAI-compatible routes, one account per provider. A turn pins one
  route; the pool switches at 80% of a route's quota (OpenRouter `/key`, Groq rate-limit headers, or a local
  counter), cools it until the provider's reset (else 24 h), and on a 429 retries the call on the next route.
  Keys come from env vars and are never logged, stored or shown; "What the LLM saw" shows route + model.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -e ".[dev,gmail]"
cd web; npm install; npm run build; cd ..
.\.venv\Scripts\python -m fincore.server.app      # http://127.0.0.1:8000 (binds localhost only)
```

Uploads need the sandbox (D22): `SANDBOX_MODE=local-subprocess` (default since the D22 tripwire: isolated child
process, timeout, memory cap on Linux, sockets disabled), `remote` (Sandcovery, once its smoke test passes) or `off` (in-process, dev only).
Check a backend with `.\.venv\Scripts\python scripts\sandbox_smoke.py --mode remote` (cold start, 5 files in
one sandbox, leftover files, sandbox destroyed, concurrent batches).

Dev UI with hot reload: `cd web; npm run dev` (proxies `/api` and `/mcp` to port 8000).

Tests: `.\.venv\Scripts\python -m pytest -q`

Contributing: `main` is protected. Work on a branch and open a pull request. Locally, `git config core.hooksPath scripts/git-hooks` installs a pre-push hook that refuses pushes to `main`.

### Configuration (`.env`, see `.env.example`)

| Setting | Default | Notes |
|---|---|---|
| `APP_NAME` | anx-money-buddy | product name, one place |
| `DEPLOY_MODE` | local | `hosted` = per-visitor in-memory sessions, Gmail off |
| `LLM_PROVIDER` | fake | `openai_compat` for OpenRouter / Groq / Cerebras / any OpenAI-compatible API |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | | provider + model are config only |
| `LLM_PROVIDER=pool`, `LLM_ROUTES`, `LLM_SWITCH_AT` | 0.8 | provider pool (D23); see `.env.example` |
| `LLM_OPENROUTER_ZDR` | true | OpenRouter calls only use zero-data-retention endpoints that don't collect data; fails closed |
| `RATE_LIMIT_PER_MINUTE` / `_PER_DAY` | 30 / 2000 | LLM runs per visitor / site-wide |
| `BASIC_AUTH_USER` / `_PASSWORD` | | protects the hosted demo |
| `RATE_LIMIT_PER_IP_MINUTE` / `_PER_IP_DAY` | 60 / 300 | LLM runs per client IP (stops clients that drop the session cookie) |
| `TRUSTED_PROXIES` | 127.0.0.1,::1 | proxies whose `X-Forwarded-For` is believed; set to the host proxy's IPs when deployed |
| `SANDBOX_MODE` | remote | `remote` (Sandcovery) / `local-subprocess` / `off` |
| `MCP_HTTP` | on locally, off hosted | remote MCP at `/mcp` is parked for hosted (R-A3) |
| `SANDCOVERY_API_KEY`, `SANDCOVERY_BASE_URL` | | needed for uploads and Gmail import |
| `PROFILE_PATH` | profile.local.toml | names, DOB, PAN, card digits, password templates, Gmail senders |

The `fake` provider is a deterministic stand-in that calls tools and answers with placeholders, so the whole
app and every test runs without an API key.

### MCP

- Claude Desktop (stdio): command `<repo>\.venv\Scripts\fincore-mcp.exe`
- Streamable HTTP: `http://127.0.0.1:8000/mcp/` (local only; off on hosted unless `MCP_HTTP=true`)

Public tools (all read-only): `list_data_coverage`, `get_spend_summary`, `get_cash_flow`, `compare_periods`,
`find_subscriptions`, `get_transactions`, `get_portfolio_summary`, `project_savings`.
Ingest, passwords and the report are never MCP tools. `sync_gmail_statements` exists only on local stdio.

### Gmail (local only)

1. Google Cloud project → enable Gmail API → OAuth consent screen (External, Testing, add yourself).
2. OAuth client (Desktop app) → save as `credentials.json` in the repo root (git-ignored).
3. Nothing to configure: the search covers the supported Indian banks' statement senders, old and new .bank.in domains
   (icicibank.com, icici.bank.in, hdfcbank.net, axis.bank.in, ...) with "statement" in the subject. To search other senders, list addresses or domains in
   `[gmail] senders` in `profile.local.toml`; that replaces the built-in list. After fetching, each email's From is
   checked against the list again, and the sender's bank decides which password patterns are tried first.
   Emails from other senders, without a PDF, or with a statement format the app cannot read are not offered again.
   The search looks back 3 months by default; the UI offers 6 months, 1 year and 2 years.
4. UI → Connect Gmail → Find statement emails → confirm → import. First run opens a browser for consent.

### Docker

```powershell
docker build -t anx-money-buddy .
docker run -p 8000:8000 -e BASIC_AUTH_USER=judge -e BASIC_AUTH_PASSWORD=change-me anx-money-buddy
```

### Deploy (GitHub Actions → GHCR → BoxLite)

`.github/workflows/docker.yml` runs on every push to `main` (and on **Run workflow**):

1. builds the Dockerfile and pushes `ghcr.io/namanm1994/anx-money-buddy:main` and `:sha-<short>` (GITHUB_TOKEN, no secrets in the image);
2. if the `BOXLITE_API_KEY` secret exists, replaces the BoxLite box `anx-money-buddy` with the new `:sha-<short>` image
   (`boxlite rm -f`, then `boxlite run -d --inbound enabled`), then runs `boxlite network tunnel anx-money-buddy 8000`
   and writes the public URL to the job summary.

The GHCR package must be **public** so BoxLite can pull it. Repository secrets (Settings → Secrets and variables → Actions):

| Secret | Needed | Goes to the box as |
|---|---|---|
| `BOXLITE_API_KEY` | yes (deploy is skipped without it) | CLI auth only |
| `BOXLITE_REST_URL` | yes | CLI target only |
| `LLM_ROUTES` | yes | `LLM_ROUTES` (`LLM_PROVIDER=pool` is set by the workflow) |
| `OPENROUTER_API_KEY`, `GROQ_API_KEY`, `CEREBRAS_API_KEY` | the ones your routes' `api_key_env` name | same names |
| `BASIC_AUTH_USER`, `BASIC_AUTH_PASSWORD` | yes for a public URL | same names |
| `SANDCOVERY_API_KEY`, `SANDCOVERY_BASE_URL` | optional | same names |

Fixed by the workflow: `DEPLOY_MODE=hosted`, `LLM_PROVIDER=pool`, `SANDBOX_MODE=local-subprocess`. A route key named in
`LLM_ROUTES` that is not in this list must be added to the workflow's pass-through list.

## Privacy limits (honest list)

- Redaction is regex + positional rules; third-party names in free-text narrations may slip through (N3/D15 open).
  The outbound guard is the last line of defence and blocks on known PII patterns and your own names.
- Files are parsed in memory and dropped after parsing. The Sandcovery HTTP integration is a scaffold until its API details are confirmed; uploads report "sandbox not configured" until then.
- Choose an LLM provider whose terms exclude training on inputs before using real statements.
