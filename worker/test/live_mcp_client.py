#!/usr/bin/env python3
"""Drive a running connector with the official MCP Python SDK over Streamable HTTP,
in both protocol eras. Needs the `mcp` package and a running server:

    cd worker && npx wrangler dev --port 8791          # in one terminal (no Cloudflare login needed)
    python worker/test/live_mcp_client.py http://127.0.0.1:8791/mcp

Exit status 0 when every check passes. The server reads the live stoodfast.com.
"""
from __future__ import annotations

import json
import sys

import anyio
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

TOOLS = ["search_formulas", "get_formula", "evaluate_formula", "get_accuracy", "get_claims", "cite_formula", "related_formulas"]


async def session_checks(client: ClientSession, era: str) -> None:
    tools = await client.list_tools()
    assert [t.name for t in tools.tools] == TOOLS, [t.name for t in tools.tools]
    found = await client.call_tool("search_formulas", {"query": "hall factor", "limit": 3})
    assert found.structured_content["data"]["results"][0]["id"] == "hall-factor"
    acc = await client.call_tool("get_accuracy", {"id": "hall-factor"})
    data = acc.structured_content["data"]
    assert data["status"] == "proven" and data["value_text"].startswith("<="), data
    value = await client.call_tool("evaluate_formula", {"id": "hall-factor", "inputs": {"S": "0.0001"}, "digits": 12})
    assert value.structured_content["data"]["value"].startswith("1.06642586066"), value.structured_content
    cite = await client.call_tool("cite_formula", {"id": "hall-factor", "style": "bibtex"})
    assert cite.structured_content["citation"]["license"] == "CC-BY-4.0"
    assert cite.structured_content["citation"]["attribution"] == "Stoodfast (stoodfast.com), by Mark Hallam"
    claims = await client.call_tool("get_claims", {"id": "colebrook-swamee-jain"})
    assert claims.structured_content["data"]["claim"]["id"] == "colebrook-swamee-jain"
    assert claims.structured_content["data"]["library_formula"]["id"] == "colebrook-friction-factor"
    peters = await client.call_tool("get_claims", {"id": "bradt-peters-reaction-cross-section"})
    assert peters.structured_content["data"]["claims"] == []                      # no audit is guessed onto a namesake
    reported = await client.call_tool("search_formulas", {"query": "rectangular matrix multiplication exponent", "limit": 2})
    assert reported.structured_content["data"]["results"][0]["accuracy"]["status"] == "reported"
    proven = await client.call_tool("search_formulas", {"status": "proven"})
    assert proven.structured_content["data"]["total"] == 7
    heavy = await client.call_tool("evaluate_formula", {"id": "kane-band-seebeck", "inputs": {"eta": "-10.0", "b_K": "0.0005"}})
    assert heavy.is_error and heavy.structured_content["error"]["code"] in ("timeout", "needs_mpmath"), heavy.structured_content
    related = await client.call_tool("related_formulas", {"id": "hall-factor", "limit": 3})
    assert len(related.structured_content["data"]["related"]) == 3
    record = await client.call_tool("get_formula", {"id": "kepler"})
    assert record.structured_content["data"]["id"] == "kepler"
    missing = await client.call_tool("get_formula", {"id": "no-such-formula"})
    assert missing.is_error and missing.structured_content["error"]["code"] == "not_found"
    resources = await client.list_resources()
    assert str(resources.resources[0].uri) == "https://stoodfast.com/llms.txt"
    text = await client.read_resource("https://stoodfast.com/llms.txt")
    assert text.contents[0].text.startswith("# Stoodfast")
    print(f"  {era}: protocol {client.protocol_version}, {len(tools.tools)} tools, 12 tool calls, 1 resource read: all correct")


async def main(url: str) -> int:
    async with streamable_http_client(url) as streams:
        async with ClientSession(streams[0], streams[1]) as client:
            init = await client.initialize()
            assert init.server_info.name == "stoodfast"
            await session_checks(client, "handshake era")
    if hasattr(ClientSession, "discover"):
        async with streamable_http_client(url) as streams:
            async with ClientSession(streams[0], streams[1]) as client:
                found = await client.discover()
                assert "2026-07-28" in found.supported_versions
                await session_checks(client, "modern era")
    print(json.dumps({"ok": True, "url": url}))
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        raise SystemExit(2)
    raise SystemExit(anyio.run(main, sys.argv[1]))
