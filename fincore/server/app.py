"""FastAPI app: REST API for the React UI, MCP at /mcp, and the built UI as static files.
One process, one container (status.md 2b)."""
from __future__ import annotations

import base64
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from fincore.agent import run_chat_turn, run_overview_turn
from fincore.categorize_llm import categorize_unknown
from fincore.config import Settings, get_settings
from fincore.facts import FactSheet
from fincore.llm.client import make_client, LLMError
from fincore.profile import Profile, load_profile
from fincore.report import generate_savings_report
from fincore.sample_data import SAMPLE_PROFILE, load_sample
from fincore.ingest_gate import ingest_pdf
from fincore.sandbox import make_sandbox
from fincore.server.mcp_server import build_mcp
from fincore.server.ratelimit import RateLimited, RateLimiter, client_ip, is_trusted, parse_networks
from fincore.server.sessions import Session, SessionManager
from fincore.tools import TOOLS, run_tool

log = logging.getLogger("fincore.api")
WEB_DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
SID_COOKIE = "sid"
DISCLAIMER = ("Not financial advice. Figures are computed from your statements; suggestions are options to "
              "consider, not recommendations from a licensed adviser.")


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


class GmailSyncIn(BaseModel):
    since_days: int = Field(default=90, ge=1, le=730)  # = gmail.DEFAULT_LOOKBACK_DAYS / MAX_LOOKBACK_DAYS
    dry_run: bool = True
    confirm_ids: list[str] | None = None
    switch_account: bool = False  # set the saved Google sign-in aside and show Google's account picker


def _model_label(settings: Settings) -> str:
    if settings.llm_provider == "fake":
        return "fake-demo-brain"
    if settings.llm_provider == "pool":
        try:
            from fincore.llm.pool import parse_routes
            return "pool: " + ", ".join(f"{r.name}:{r.model}" for r in parse_routes(settings.llm_routes))
        except LLMError:
            return "pool (misconfigured)"
    return settings.llm_model


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    sessions = SessionManager(settings)
    limiter = RateLimiter(settings.rate_limit_per_minute, settings.rate_limit_per_day,
                          settings.rate_limit_per_ip_minute, settings.rate_limit_per_ip_day)
    trusted = parse_networks(settings.trusted_proxies)
    mcp_app = build_mcp(settings, sessions.mcp_session).http_app(path="/") if settings.mcp_http_enabled else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if mcp_app is None:
            yield
            return
        async with mcp_app.lifespan(app):
            yield

    app = FastAPI(title=settings.app_name, lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.settings, app.state.sessions, app.state.limiter = settings, sessions, limiter

    # ------------------------------------------------------------ middleware
    @app.middleware("http")
    async def basic_auth_and_session(request: Request, call_next):
        if settings.basic_auth_user and settings.basic_auth_password and request.url.path != "/api/health":
            if not _auth_ok(request.headers.get("authorization", ""), settings):
                return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="demo"'})
        sid = request.cookies.get(SID_COOKIE)
        new_sid = None
        if settings.is_hosted and not sid:
            new_sid = sid = SessionManager.new_sid()
        request.state.sid = sid
        response = await call_next(request)
        if new_sid:
            response.set_cookie(SID_COOKIE, new_sid, httponly=True, samesite="lax", secure=True, max_age=7200)
        return response

    def session(request: Request) -> Session:
        return sessions.get(getattr(request.state, "sid", None))

    def charge(request: Request) -> None:
        """Count one LLM run against the session, the client IP and the site (raises RateLimited)."""
        ip = client_ip(request.client.host if request.client else None, request.headers.get("x-forwarded-for"), trusted)
        if is_trusted(ip, trusted):  # behind a proxy that sent no X-Forwarded-For: the IP says nothing about the
            ip = None                # visitor, and one shared bucket would throttle everyone, so session-only
        limiter.check(getattr(request.state, "sid", None), ip)

    def llm_budget(request: Request) -> None:
        try:
            charge(request)
        except RateLimited as exc:
            raise HTTPException(429, str(exc), headers={"Retry-After": str(exc.retry_after)}) from exc

    def guard_names(s: Session) -> list[str]:
        """Profile names plus names learned from statement headers (kept in the session's token map)."""
        learned = [k.split(":", 1)[1] for k in s.store.token_map.tokens if k.startswith("NAME:")]
        return list(s.profile.names) + [n for n in learned if n not in s.profile.names]

    def categorize_after_ingest(request: Request, s: Session) -> dict | None:
        """D6 fallback after every ingest: unique unknown merchants -> one guarded LLM call. Best effort;
        counts against the hosted LLM budget and is skipped silently when the budget is spent."""
        def client() -> Any:
            try:
                charge(request)
            except RateLimited as exc:
                raise LLMError("LLM budget spent") from exc
            return make_client(settings)

        return categorize_unknown(s.store, client, guard_names(s)).to_dict()

    # ------------------------------------------------------------ meta
    @app.get("/api/health")
    def health() -> dict:
        return {"ok": True}

    @app.get("/api/meta")
    def meta(s: Session = Depends(session)) -> dict:
        return {
            "app_name": settings.app_name,
            "mode": settings.deploy_mode,
            "llm": {"provider": settings.llm_provider, "model": _model_label(settings)},
            "features": {"gmail": settings.gmail_enabled, "uploads": True, "sandbox": settings.sandbox_mode,
                         "sandbox_fallback": settings.sandbox_fallback if settings.sandbox_mode == "remote" else "none"},
            "limits": {"chat_rounds": settings.chat_max_rounds, "chat_tool_calls": settings.chat_max_tool_calls,
                       "chat_llm_calls": settings.chat_max_llm_calls, "chat_seconds": settings.chat_max_seconds,
                       **limiter.usage()},
            "session": {"data": s.label, "statements": len(s.store.statements())},
            "disclaimer": DISCLAIMER,
            "upload_notice": (f"PDF, CSV or TXT, up to {settings.max_upload_mb} MB each. Files are deleted right after parsing."
                              if settings.is_hosted else
                              "Files stay on this computer. Only redacted aggregates are sent to the language model."),
        }

    # ------------------------------------------------------------ data in
    @app.post("/api/sample")
    def sample(request: Request, s: Session = Depends(session)) -> dict:
        s.store.clear()
        results = load_sample(s.store)
        s.profile, s.label = SAMPLE_PROFILE, "sample"
        return {"results": results, "categorize": categorize_after_ingest(request, s)}

    @app.post("/api/upload")
    async def upload(request: Request, files: list[UploadFile] = File(...), categorize: bool = True,
                     s: Session = Depends(session)) -> dict:
        """categorize=false: the web app sends files one at a time (for a real progress bar) and calls
        /api/categorize once at the end, so the LLM fallback runs once per batch, not once per file."""
        if s.label == "sample":
            s.store.clear()
            s.profile = Profile() if settings.is_hosted else load_profile(settings.profile_path)
        sandbox = make_sandbox(settings)
        out = []
        limit = settings.max_upload_mb * 1024 * 1024
        with sandbox.batch():  # one remote sandbox per upload batch, destroyed at the end
            for f in files[:24]:
                data = await f.read(limit + 1)
                try:
                    res = ingest_pdf(s.store, f.filename or "upload", data, s.profile, sandbox, settings)  # D20 gate
                finally:
                    del data  # raw file dropped right after parse (P7)
                    await f.close()
                out.append(res.to_dict() | {"name": f.filename})
        categorized = None
        if any(r["status"] == "added" for r in out):
            s.label = "uploads"
            if categorize:
                categorized = categorize_after_ingest(request, s)
        return {"results": out, "categorize": categorized}

    @app.post("/api/categorize")
    def categorize(request: Request, s: Session = Depends(session)) -> dict:
        """The categorisation step on its own: the end of a one-file-at-a-time upload."""
        if not s.store.statements():
            return {"categorize": None}
        return {"categorize": categorize_after_ingest(request, s)}

    @app.delete("/api/data")
    def delete_data(s: Session = Depends(session)) -> dict:
        s.store.clear()
        s.label = "empty"
        return {"deleted": True}

    @app.get("/api/statements")
    def statements(s: Session = Depends(session)) -> dict:
        rows = s.store.statements()
        for r in rows:
            r.pop("opening", None)
            r.pop("closing", None)
        return {"statements": rows}

    # ------------------------------------------------------------ tools (dashboard, no LLM)
    @app.post("/api/tools/{name}")
    def tool(name: str, args: dict[str, Any] | None = None, s: Session = Depends(session)) -> dict:
        if name not in TOOLS:
            raise HTTPException(404, "unknown tool")
        try:
            return run_tool(name, s.store, FactSheet(), args or {})
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)[:200]) from exc

    @app.get("/api/dashboard/home")
    def home(currency: str | None = None, s: Session = Depends(session)) -> dict:
        from fincore.home import home_summary
        return home_summary(s.store, FactSheet(), currency=currency)

    @app.get("/api/dashboard/category_pie")
    def pie(period: str = "all", top: int = 6, currency: str | None = None, s: Session = Depends(session)) -> dict:
        from fincore.tools import Ctx, category_pie, currency_meta
        try:
            ctx = Ctx(s.store.in_currency(currency), FactSheet())
            return {**category_pie(ctx, period, top), **currency_meta(ctx.store)}
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)[:200]) from exc

    # ------------------------------------------------------------ LLM features
    @app.post("/api/report", dependencies=[Depends(llm_budget)])
    def report(s: Session = Depends(session)) -> dict:
        try:
            client = make_client(settings)
        except LLMError as exc:
            raise HTTPException(503, str(exc)) from exc
        return generate_savings_report(s.store, client, guard_names(s)).to_dict()

    @app.post("/api/chat", dependencies=[Depends(llm_budget)])
    def chat(body: ChatIn, s: Session = Depends(session)) -> dict:
        try:
            client = make_client(settings)
        except LLMError as exc:
            raise HTTPException(503, str(exc)) from exc
        if not s.store.statements():
            return {"answer": "Load your statements or the sample data first.", "status": "empty", "steps": [],
                    "trace": [], "facts_used": [], "notice": "", "blocked": None, "counts": {}}
        return run_chat_turn(s.store, client, body.message, settings, guard_names(s), s.profile).to_dict()

    @app.post("/api/overview", dependencies=[Depends(llm_budget)])
    def overview(s: Session = Depends(session)) -> dict:
        """D19: one agent turn after ingest (summary, charts, suggested questions).
        The static dashboard stays as the instant home and the fallback if this fails."""
        try:
            client = make_client(settings)
        except LLMError as exc:
            raise HTTPException(503, str(exc)) from exc
        if not s.store.statements():
            raise HTTPException(409, "no statements loaded")
        return run_overview_turn(s.store, client, settings, guard_names(s), s.profile).to_dict()

    # ------------------------------------------------------------ Gmail (local only)
    @app.post("/api/gmail/sync")
    def gmail_sync(request: Request, body: GmailSyncIn, s: Session = Depends(session)) -> dict:
        if not settings.gmail_enabled:
            raise HTTPException(403, "Gmail is available when running locally.")
        from fincore import gmail
        try:
            service = gmail.get_service(settings.gmail_credentials_path, settings.gmail_token_path,
                                        choose_account=body.switch_account and body.dry_run)
            out = gmail.sync(service, s.store, s.profile, make_sandbox(settings), settings,
                             date.today() - timedelta(days=body.since_days), body.dry_run, body.confirm_ids)
        except gmail.GmailNotConfigured as exc:
            raise HTTPException(409, str(exc)) from exc
        if not body.dry_run and any(r.get("status") == "added" for r in out.get("results", [])):
            s.label = "gmail"
            out["categorize"] = categorize_after_ingest(request, s)
        return out

    # ------------------------------------------------------------ MCP + UI
    if mcp_app is not None:
        app.mount("/mcp", mcp_app)

    if WEB_DIST.exists():
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith(("api/", "mcp")):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            target = (WEB_DIST / path).resolve()
            if path and target.is_file() and WEB_DIST in target.parents:
                return FileResponse(target)
            return FileResponse(WEB_DIST / "index.html")

    return app


def _auth_ok(header: str, settings: Settings) -> bool:
    if not header.lower().startswith("basic "):
        return False
    try:
        user, _, pw = base64.b64decode(header[6:]).decode().partition(":")
    except Exception:  # noqa: BLE001
        return False
    return secrets.compare_digest(user, settings.basic_auth_user) and secrets.compare_digest(pw, settings.basic_auth_password)


def main() -> None:
    import uvicorn
    settings = get_settings()
    host = "0.0.0.0" if settings.is_hosted else settings.host  # local binds 127.0.0.1 only
    uvicorn.run(create_app(settings), host=host, port=settings.port)


if __name__ == "__main__":
    main()
