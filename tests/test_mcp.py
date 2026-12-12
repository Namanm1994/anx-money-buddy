import asyncio
import json

from fastmcp import Client

from fincore.config import Settings
from fincore.sample_data import SAMPLE_PROFILE, load_sample
from fincore.server.mcp_server import build_mcp
from fincore.server.sessions import Session
from fincore.store import Store

PUBLIC = {"list_data_coverage", "get_spend_summary", "get_cash_flow", "compare_periods", "find_subscriptions",
          "get_transactions", "get_portfolio_summary", "project_savings"}


def _server(local_stdio=False):
    store = Store()
    load_sample(store)
    sess = Session("t", store, SAMPLE_PROFILE)
    return build_mcp(Settings(_env_file=None), lambda: sess, local_stdio=local_stdio)


def test_public_tools_are_read_only_and_exclude_ingest():
    async def go():
        async with Client(_server()) as c:
            tools = await c.list_tools()
            names = {t.name for t in tools}
            assert names == PUBLIC
            assert all(t.annotations and t.annotations.read_only_hint for t in tools)
            res = await c.call_tool("compare_periods", {"month_a": "2026-09", "month_b": "2026-10"})
            data = json.loads(res.content[0].text)
            assert data["month_b"] == "October 2026"
    asyncio.run(go())


def test_gmail_tool_only_on_local_stdio():
    async def go():
        async with Client(_server(local_stdio=True)) as c:
            names = {t.name for t in await c.list_tools()}
            assert "sync_gmail_statements" in names
            schema = next(t for t in await c.list_tools() if t.name == "sync_gmail_statements").input_schema
            assert "password" not in json.dumps(schema).lower()
    asyncio.run(go())
