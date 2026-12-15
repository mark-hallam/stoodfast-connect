// The npx stdio server, end to end: a real child process, a scripted JSON-RPC session over its
// stdin and stdout, and a local HTTP server standing in for stoodfast.com (spec/fixtures/site).
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import type { ChildProcessWithoutNullStreams } from "node:child_process";
import { readFile } from "node:fs/promises";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { createInterface } from "node:readline";
import { after, before, test } from "node:test";
import { fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../../", import.meta.url));
const CLI = fileURLToPath(new URL("../src/cli.ts", import.meta.url));
const TOOLS = ["search_formulas", "get_formula", "evaluate_formula", "get_accuracy", "get_claims", "cite_formula", "related_formulas"];
const requests: string[] = [];
const site = createServer(async (req, res) => {
  const path = decodeURIComponent((req.url ?? "/").split("?")[0]).replace(/^\/+/, "");
  requests.push(path);
  if (path.includes("..")) { res.writeHead(400).end(); return; }
  try {
    const body = await readFile(`${ROOT}spec/fixtures/site/${path}`);
    res.writeHead(200, { "content-type": path.endsWith(".json") ? "application/json" : "text/plain" }).end(body);
  } catch {
    res.writeHead(404).end("not found");
  }
});
let baseUrl = "";
before(async () => {
  await new Promise<void>((resolve) => site.listen(0, "127.0.0.1", resolve));
  baseUrl = `http://127.0.0.1:${(site.address() as AddressInfo).port}`;
});
after(() => { site.close(); });

class Session {
  proc: ChildProcessWithoutNullStreams;
  private lines: string[] = [];
  private waiting: ((line: string) => void)[] = [];
  private nextId = 0;
  stderr = "";
  constructor() {
    this.proc = spawn(process.execPath, [CLI], { env: { ...process.env, STOODFAST_BASE_URL: baseUrl } });
    this.proc.stderr.on("data", (d) => { this.stderr += String(d); });
    createInterface({ input: this.proc.stdout }).on("line", (line) => {
      const next = this.waiting.shift();
      if (next) next(line); else this.lines.push(line);
    });
  }
  raw(text: string) { this.proc.stdin.write(text); }
  read(): Promise<any> {
    const have = this.lines.shift();
    const line = have !== undefined ? Promise.resolve(have) : new Promise<string>((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error("no answer from the server: " + this.stderr)), 15_000);
      this.waiting.push((l) => { clearTimeout(timer); resolve(l); });
    });
    return line.then((l) => JSON.parse(l));
  }
  async request(method: string, params?: unknown): Promise<any> {
    const id = ++this.nextId;
    this.raw(JSON.stringify({ jsonrpc: "2.0", id, method, ...(params === undefined ? {} : { params }) }) + "\n");
    const reply = await this.read();
    assert.equal(reply.id, id);
    return reply;
  }
  async tool(name: string, args: unknown): Promise<any> {
    const { result } = await this.request("tools/call", { name, arguments: args });
    assert.deepEqual(JSON.parse(result.content[0].text), result.structuredContent);
    assert.equal(result.isError, !result.structuredContent.ok);
    return result.structuredContent;
  }
  close(): Promise<number | null> {
    this.proc.stdin.end();
    return new Promise((resolve) => this.proc.once("exit", (code) => resolve(code)));
  }
}

test("a scripted MCP session over stdio: handshake, every tool, resources, errors", async () => {
  const s = new Session();
  const init = (await s.request("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "t", version: "0" } })).result;
  assert.equal(init.protocolVersion, "2025-06-18");
  assert.equal(init.serverInfo.name, "stoodfast");
  s.raw(JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" }) + "\n");
  assert.deepEqual((await s.request("ping")).result, {});
  const tools = (await s.request("tools/list")).result.tools;
  assert.deepEqual(tools.map((t: any) => t.name), TOOLS);
  assert.ok(tools.every((t: any) => t.annotations.readOnlyHint === true));

  const found = await s.tool("search_formulas", { query: "hall factor", limit: 3 });
  assert.equal(found.data.results[0].id, "hall-factor");
  assert.equal(found.data.results[0].accuracy.status, "proven");
  assert.equal((await s.tool("get_formula", { id: "hall-factor" })).data.target.name, "r_H");
  const value = await s.tool("evaluate_formula", { id: "hall-factor", inputs: { S: "0.0001" }, digits: 12 });
  assert.match(value.data.value, /^1\.06642586066/);
  assert.equal(value.data.self_check.passed, true);
  assert.equal((await s.tool("get_accuracy", { id: "hall-factor" })).data.status, "proven");
  assert.equal((await s.tool("get_claims", { id: "peters-mandel" })).data.library_formula.id, "peters-eccentric-inspiral-time");
  assert.deepEqual((await s.tool("get_claims", { id: "bradt-peters-reaction-cross-section" })).data.claims, []);
  const cited = await s.tool("cite_formula", { id: "hall-factor", style: "bibtex" });
  assert.match(cited.data.bibtex, /^@misc\{stoodfast_hall_factor,/);
  assert.equal(cited.citation.license, "CC-BY-4.0");
  assert.equal(cited.citation.attribution, "Stoodfast (stoodfast.com), by Mark Hallam");
  assert.equal(cited.citation.url, "https://stoodfast.com/formulas/hall-factor.json".replace("https://stoodfast.com", baseUrl));
  assert.ok((await s.tool("related_formulas", { id: "hall-factor", limit: 3 })).data.related.length === 3);
  assert.equal((await s.tool("get_formula", { id: "no-such-formula" })).error.code, "not_found");
  assert.equal((await s.tool("get_formula", { id: "../../etc/passwd" })).error.code, "invalid_input");
  assert.equal((await s.tool("evaluate_formula", { id: "kepler", inputs: { a: "process.exit(1)", M: 1, m: 1 } })).error.code, "invalid_input");

  const resources = (await s.request("resources/list")).result.resources;
  assert.equal(resources[0].uri, "https://stoodfast.com/llms.txt");
  assert.match((await s.request("resources/read", { uri: "https://stoodfast.com/llms.txt" })).result.contents[0].text, /^# Stoodfast/);
  assert.equal((await s.request("resources/read", { uri: "file:///etc/passwd" })).error.code, -32002);
  assert.equal((await s.request("tools/call", { name: "delete_everything", arguments: {} })).error.code, -32602);
  assert.equal((await s.request("no/such/method")).error.code, -32601);
  assert.equal(await s.close(), 0);
  assert.ok(!requests.some((p) => /catalog\.json|published-claims\.json|graph\.json|all\.json/.test(p)), "no large file was downloaded");
  assert.ok(!requests.some((p) => p.includes("passwd")));
});

test("garbage on the wire does not stop the server; batches and the 2026-07-28 era work", async () => {
  const s = new Session();
  s.raw("this is not json\n");
  assert.equal((await s.read()).error.code, -32700);
  s.raw('{"id": 1, "method": "ping"}\n');
  assert.equal((await s.read()).error.code, -32600);
  s.raw("\n\n");
  s.raw(JSON.stringify({ jsonrpc: "2.0", id: 7, method: "tools/call", params: { name: "get_formula", arguments: { id: "a".repeat(1_100_000) } } }) + "\n");
  assert.match((await s.read()).error.message, /larger than/);
  assert.deepEqual((await s.request("ping")).result, {});
  s.raw(JSON.stringify([{ jsonrpc: "2.0", id: "a", method: "ping" }, { jsonrpc: "2.0", method: "notifications/initialized" }, { jsonrpc: "2.0", id: "b", method: "tools/list" }]) + "\n");
  assert.deepEqual((await s.read()).map((r: any) => r.id), ["a", "b"]);
  const meta = { "io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {} };
  const discovered = (await s.request("server/discover", { _meta: meta })).result;
  assert.deepEqual(discovered.supportedVersions, ["2026-07-28"]);
  assert.equal(discovered.resultType, "complete");
  const called = (await s.request("tools/call", { name: "get_accuracy", arguments: { id: "kepler" }, _meta: meta })).result;
  assert.equal(called.resultType, "complete");
  assert.equal(called.structuredContent.data.status, "measured");
  // requests sent together are answered in the order they were sent
  for (let i = 0; i < 5; i++) s.raw(JSON.stringify({ jsonrpc: "2.0", id: `q${i}`, method: i % 2 ? "ping" : "tools/call", params: i % 2 ? undefined : { name: "get_formula", arguments: { id: "kepler" } } }) + "\n");
  const order = [];
  for (let i = 0; i < 5; i++) order.push((await s.read()).id);
  assert.deepEqual(order, ["q0", "q1", "q2", "q3", "q4"]);
  assert.equal(await s.close(), 0);
});

test("--version and --help print and exit", async () => {
  for (const flag of ["--version", "--help"]) {
    const proc = spawn(process.execPath, [CLI, flag]);
    let out = "";
    proc.stdout.on("data", (d) => { out += String(d); });
    const code = await new Promise((resolve) => proc.once("exit", resolve));
    assert.equal(code, 0);
    assert.match(out, flag === "--version" ? /@stoodfast\/mcp 0\.1\.2/ : /npx -y @stoodfast\/mcp/);
  }
});
