"""FastMCP server: the public, read-only tool list (status.md 2e).

Same core functions as the REST API. Transports: stdio (Claude Desktop) and
streamable HTTP mounted at /mcp by the FastAPI app. Ingest, passwords and the
report (which makes our own LLM call) are deliberately NOT exposed (F6, D14).
`sync_gmail_statements` exists only on the local stdio server.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Callable

from fastmcp import FastMCP

from fincore.config import Settings, get_settings
from fincore.facts import FactSheet
from fincore.server.sessions import Session, SessionManager
from fincore.tools import run_tool

READ_ONLY = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}

INSTRUCTIONS = """Personal-finance analysis over the user's own bank and card statements (amounts in INR).
Call list_data_coverage first to see which accounts and months exist. Every number in a result is a
fact {id, value, display}: quote the display string exactly and never recompute numbers yourself.
Descriptions are redacted ([PERSON_1], [UPI_2], [REF]). All tools are read-only."""


def build_mcp(settings: Settings, session_provider: Callable[[], Session], local_stdio: bool = False) -> FastMCP:
    mcp = FastMCP(name=settings.app_name, instructions=INSTRUCTIONS)

    def run(name: str, **args) -> str:
        out = run_tool(name, session_provider().store, FactSheet(), args)
        return json.dumps(out, ensure_ascii=False, default=str)

    @mcp.tool(annotations=READ_ONLY)
    def list_data_coverage() -> str:
        """Accounts and months that have statements, gaps, incomplete months and missing-card warnings. Call this first."""
        return run("list_data_coverage")

    @mcp.tool(annotations=READ_ONLY)
    def get_spend_summary(period: str = "all") -> str:
        """Spending by category with shares, top merchants and change vs the previous month.
        period: 'all', 'latest', 'YYYY-MM', 'YYYY-MM:YYYY-MM' or 'last_N_months'."""
        return run("get_spend_summary", period=period)

    @mcp.tool(annotations=READ_ONLY)
    def get_cash_flow(period: str = "all") -> str:
        """Income, spending, card bills paid (not counted as spend), invested, net cash flow and savings rate,
        in total and by month. period as in get_spend_summary."""
        return run("get_cash_flow", period=period)

    @mcp.tool(annotations=READ_ONLY)
    def compare_periods(month_a: str, month_b: str) -> str:
        """Compare spending between two months (YYYY-MM): category changes, biggest movers, new merchants."""
        return run("compare_periods", month_a=month_a, month_b=month_b)

    @mcp.tool(annotations=READ_ONLY)
    def find_subscriptions() -> str:
        """Recurring payments with monthly cost, overlapping services and the saving from keeping just one."""
        return run("find_subscriptions")

    @mcp.tool(annotations=READ_ONLY)
    def get_transactions(category: str | None = None, month: str | None = None, merchant: str | None = None,
                         account_id: str | None = None, limit: int = 20) -> str:
        """Redacted transactions behind a number. Filters: category, month (YYYY-MM), merchant, account_id. limit <= 50."""
        return run("get_transactions", category=category, month=month, merchant=merchant,
                   account_id=account_id, limit=limit)

    @mcp.tool(annotations=READ_ONLY)
    def get_portfolio_summary() -> str:
        """Mutual-fund holdings the user already owns: value, invested, gain, allocation and monthly SIPs."""
        return run("get_portfolio_summary")

    @mcp.tool(annotations=READ_ONLY)
    def project_savings(monthly_amount: float, years: int = 10, expected_return: float = 8.0) -> str:
        """Project a monthly investment over N years at an ASSUMED annual return (%), and compare it with the
        user's average monthly surplus. An illustration, not a forecast."""
        return run("project_savings", monthly_amount=monthly_amount, years=years, expected_return=expected_return)

    if local_stdio and settings.gmail_enabled:
        @mcp.tool()
        def sync_gmail_statements(since_days: int = 60, dry_run: bool = True) -> str:
            """Local only. Find (dry_run=true) or import bank statement PDFs from the user's Gmail, using the
            sender allowlist in the local profile. Takes no secrets; returns redacted per-file summaries."""
            from fincore import gmail
            from fincore.sandbox import make_sandbox
            s = session_provider()
            service = gmail.get_service(settings.gmail_credentials_path, settings.gmail_token_path, interactive=False)
            out = gmail.sync(service, s.store, s.profile, make_sandbox(settings),
                             date.today() - timedelta(days=max(1, min(since_days, 400))), dry_run=dry_run)
            return json.dumps(out, default=str)

    return mcp


def main_stdio() -> None:
    settings = get_settings()
    sessions = SessionManager(settings)
    build_mcp(settings, sessions.mcp_session, local_stdio=True).run("stdio", show_banner=False)


if __name__ == "__main__":
    main_stdio()
