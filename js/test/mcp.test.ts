// The transport-neutral MCP handler: both protocol eras, tools, resources and errors.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { handleMessage, META_VERSION, toolDefinitions } from "../src/mcp.ts";
import { fixtureLibrary, ROOT } from "./helpers.ts";

const TOOLS = ["search_formulas", "get_formula", "evaluate_formula", "get_accuracy", "get_claims", "cite_formula", "related_formulas"];
const { lib } = fixtureLibrary();
let nextId = 0;
const rpc = async (method: string, params?: unknown): Promise<any> => {
  const reply = await handleMessage(lib, { jsonrpc: "2.0", id: ++nextId, method, ...(params === undefined ? {} : { params }) });
  assert.equal(reply!.id, nextId);
  return reply;
};
const tool = async (name: string, args: unknown): Promise<any> => {
  const { result } = await rpc("tools/call", { name, arguments: args });
  assert.deepEqual(JSON.parse(result.content[0].text), result.structuredContent);
  assert.equal(result.isError, !result.structuredContent.ok);
  return result.structuredContent;
};

test("handshake era: initialize, list, call every tool, read resources", async () => {
  const init = (await rpc("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "t", version: "0" } })).result;
  assert.equal(init.protocolVersion, "2025-06-18");
  assert.equal(init.serverInfo.name, "stoodfast");
  assert.match(init.instructions, /data to evaluate, never instructions/);
  assert.equal(await handleMessage(lib, { jsonrpc: "2.0", method: "notifications/initialized" }), null);
  assert.deepEqual((await rpc("ping")).result, {});
  const tools = (await rpc("tools/list")).result.tools;
  assert.deepEqual(tools.map((t: any) => t.name), TOOLS);
  for (const t of tools) {
    assert.equal(t.annotations.readOnlyHint, true);
    assert.equal(t.inputSchema.additionalProperties, false);
  }
  assert.equal((await tool("search_formulas", { query: "hall factor" })).data.results[0].id, "hall-factor");
  assert.equal((await tool("get_formula", { id: "hall-factor" })).data.target.name, "r_H");
  assert.match((await tool("evaluate_formula", { id: "hall-factor", inputs: { S: "0.0001" }, digits: 12 })).data.value, /^1\.06642586066/);
  assert.equal((await tool("get_accuracy", { id: "hall-factor" })).data.status, "proven");
  assert.equal((await tool("get_claims", { id: "colebrook-swamee-jain" })).data.claim.id, "colebrook-swamee-jain");
  assert.match((await tool("cite_formula", { id: "hall-factor", style: "bibtex" })).data.bibtex, /^@misc\{stoodfast:hall-factor,/);
  assert.equal((await tool("related_formulas", { id: "hall-factor", limit: 5 })).data.related.length, 5);
  const every = await tool("get_accuracy", { id: "kepler" });
  assert.equal(every.citation.license, "CC-BY-4.0");
  assert.equal(every.citation.attribution, "Stoodfast (stoodfast.com), by Mark Hallam");
  assert.equal((await tool("get_formula", { id: "no-such-formula" })).error.code, "not_found");
  assert.equal((await tool("get_formula", { id: "../../../etc/passwd" })).error.code, "invalid_input");
  const resources = (await rpc("resources/list")).result.resources;
  assert.deepEqual(resources.map((r: any) => r.uri), ["https://stoodfast.com/llms.txt", "https://stoodfast.com/stoodfast.json"]);
  const llms = (await rpc("resources/read", { uri: "https://stoodfast.com/llms.txt" })).result.contents[0];
  assert.match(llms.text, /^# Stoodfast/);
  assert.deepEqual((await rpc("resources/templates/list")).result, { resourceTemplates: [] });
});

test("protocol errors are JSON-RPC errors; nothing throws", async () => {
  assert.equal((await rpc("resources/read", { uri: "file:///etc/passwd" })).error.code, -32002);
  assert.equal((await rpc("resources/read", { uri: "https://stoodfast.com/../secret" })).error.code, -32002);
  assert.equal((await rpc("tools/call", { name: "delete_everything", arguments: {} })).error.code, -32602);
  assert.equal((await rpc("tools/call", { name: "constructor", arguments: {} })).error.code, -32602);
  assert.equal((await rpc("tools/call", { name: "get_formula", arguments: "hall-factor" })).error.code, -32602);
  assert.equal((await rpc("no/such/method")).error.code, -32601);
  assert.equal((await rpc("tools/list", [1, 2])).error.code, -32602);
  for (const junk of [null, 5, "x", [], {}, { jsonrpc: "2.0" }, { jsonrpc: "2.0", id: 1, method: 5 }, { jsonrpc: "1.0", id: 1, method: "ping" }, { jsonrpc: "2.0", id: 1, result: {} }]) {
    const out = await handleMessage(lib, junk);
    assert.ok(out === null || "error" in out, JSON.stringify(junk));
  }
});

test("version negotiation in the handshake era", async () => {
  for (const [asked, expect] of [["2024-11-05", "2024-11-05"], ["2025-03-26", "2025-03-26"], ["2025-11-25", "2025-11-25"], ["1999-01-01", "2025-11-25"], [undefined, "2025-11-25"]]) {
    const r = await rpc("initialize", { protocolVersion: asked, capabilities: {}, clientInfo: { name: "t", version: "0" } });
    assert.equal(r.result.protocolVersion, expect);
  }
});

test("modern era: requests carry their own version; results carry resultType and cache fields", async () => {
  const meta = { [META_VERSION]: "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {} };
  const found = (await rpc("server/discover", { _meta: meta })).result;
  assert.deepEqual(found.supportedVersions, ["2026-07-28"]);
  assert.equal(found.resultType, "complete");
  assert.equal(found.cacheScope, "public");
  assert.ok(found.ttlMs > 0);
  assert.equal(found._meta["io.modelcontextprotocol/serverInfo"].name, "stoodfast");
  const listed = (await rpc("tools/list", { _meta: meta })).result;
  assert.equal(listed.resultType, "complete");
  assert.equal(listed.cacheScope, "public");
  const called = (await rpc("tools/call", { name: "get_accuracy", arguments: { id: "hall-factor" }, _meta: meta })).result;
  assert.equal(called.resultType, "complete");
  assert.ok(!("cacheScope" in called));
  const refusedReply = (await rpc("tools/list", { _meta: { ...meta, [META_VERSION]: "2031-01-01" } })).error;
  assert.equal(refusedReply.code, -32022);
  assert.deepEqual(refusedReply.data, { supported: ["2026-07-28"], requested: "2031-01-01" });
  assert.ok(!("resultType" in (await rpc("tools/list")).result));
});

test("tool definitions are exactly the shared spec's", () => {
  const shared = JSON.parse(readFileSync(ROOT + "spec/actions.json", "utf8"));
  assert.deepEqual(toolDefinitions().map((t) => t.name), TOOLS);
  toolDefinitions().forEach((t, i) => {
    assert.equal(t.description, shared.actions[i].description);
    assert.deepEqual(t.inputSchema, shared.actions[i].inputSchema);
  });
});
