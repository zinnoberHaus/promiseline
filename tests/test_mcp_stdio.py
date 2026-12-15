"""Start the real MCP server over stdio and talk to it, as an agent would."""

from __future__ import annotations

import asyncio
import sys

import pytest

mcp = pytest.importorskip("mcp")
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

TOOLS = {"promises_for", "list_promises", "get_promise", "what_breaks_if_changed", "who_owns", "draft_promise"}


async def _talk(project: str) -> tuple[set[str], str, str]:
    params = StdioServerParameters(command=sys.executable, args=["-m", "promiseline", "mcp", "--project-dir", project])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            context = (await session.call_tool("promises_for", {"table": "orders"})).content[0].text
            refused = (await session.call_tool("draft_promise", {
                "promise": "Most payments show up.", "promise_id": "payments_reach_order_totals",
                "starts_at": "raw_payments", "ends_at": "orders", "checks": [],
            })).content[0].text
            return tools, context, refused


def test_server_starts_and_serves_the_promises(sample):
    from promiseline import cli

    sample.promise_path.write_text(cli.approve_text(sample.promise_path.read_text(), "Dana Lee", "2026-12-15"))
    tools, context, refused = asyncio.run(_talk(str(sample.root)))
    assert TOOLS <= tools
    assert "payments_reach_order_totals" in context
    assert "only its owner can change it" in refused
