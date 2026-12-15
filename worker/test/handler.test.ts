// The hosted connector, driven through its fetch handler with the fixture site behind it.
// No network: the handler's upstream fetch is the fake site from the package's tests.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fakeSite, ROOT } from "../../js/test/helpers.ts";
import { argsFromQuery, createHandler, decodeHeaderValue, MAX_BODY_BYTES, serverCard } from "../src/handler.ts";
import { SPEC } from "../../js/src/spec.ts";

const ORIGIN = "https://mcp.example.test";
const site = fakeSite();
const openapi = JSON.parse(readFileSync(ROOT + "openapi/openapi-connector.json", "utf8"));
const handle = createHandler({ fetch: site.fetch, openapi });
const TOOLS = ["search_formulas", "get_formula", "evaluate_formula", "get_accuracy", "get_claims", "cite_formula", "related_formulas"];

let nextId = 0;
const post = (path: string, body: unknown, headers: Record<string, string> = {}) =>
  handle(new Request(ORIGIN + path, { method: "POST", headers: { "content-type": "application/json", accept: "application/json, text/event-stream", ...headers },
    body: typeof body === "string" ? body : JSON.stringify(body) }));
const rpc = async (method: string, params?: unknown, headers: Record<string, string> = {}): Promise<any> => {
  const response = await post("/mcp", { jsonrpc: "2.0", id: ++nextId, method, ...(params === undefined ? {} : { params }) }, headers);
  assert.match(response.headers.get("content-type")!, /^application\/json/);
  return { status: response.status, headers: response.headers, body: await response.json() };
};
const get = async (path: string): Promise<any> => {
  const response = await handle(new Request(ORIGIN + path));
  const type = response.headers.get("content-type") ?? "";
  return { status: response.status, headers: response.headers, body: type.includes("json") ? await response.json() : await response.text() };
};

test("MCP over stateless HTTP: handshake era, every tool, resources", async () => {
  const init = await rpc("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "t", version: "0" } });
  assert.equal(init.status, 200);
  assert.equal(init.body.result.protocolVersion, "2025-06-18");
  assert.equal(init.headers.get("mcp-session-id"), null);                       // stateless: no session is issued
  assert.equal(init.headers.get("access-control-allow-origin"), "*");
  const notified = await post("/mcp", { jsonrpc: "2.0", method: "notifications/initialized" }, { "mcp-protocol-version": "2025-06-18" });
  assert.equal(notified.status, 202);
  assert.equal(await notified.text(), "");
  const tools = (await rpc("tools/list", undefined, { "mcp-protocol-version": "2025-06-18" })).body.result.tools;
  assert.deepEqual(tools.map((t: any) => t.name), TOOLS);
  const call = async (name: string, args: unknown) => (await rpc("tools/call", { name, arguments: args })).body.result.structuredContent;
  assert.equal((await call("search_formulas", { query: "hall factor" })).data.results[0].id, "hall-factor");
  assert.equal((await call("get_formula", { id: "hall-factor" })).citation.fingerprint.slice(0, 5), "nff1:");
  assert.match((await call("evaluate_formula", { id: "hall-factor", inputs: { S: "0.0001" }, digits: 12 })).data.value, /^1\.06642586066/);
  assert.match((await call("get_accuracy", { id: "hall-factor" })).data.quote, /^proven <= 0\.0055% \(relative error\) for /);
  assert.equal((await call("get_claims", { id: "colebrook-friction-factor" })).data.claims[0].match, "linked");
  assert.deepEqual((await call("get_claims", { id: "bradt-peters-reaction-cross-section" })).data.claims, []);
  const reported = await call("search_formulas", { query: "rectangular matrix multiplication exponent", limit: 2 });
  assert.equal(reported.data.results[0].accuracy.status, "reported");
  const cited = await call("cite_formula", { id: "hall-factor" });
  assert.equal(cited.citation.license, "CC-BY-4.0");
  assert.equal(cited.citation.attribution, "Stoodfast (stoodfast.com), by Mark Hallam");
  assert.equal((await call("related_formulas", { id: "hall-factor", limit: 3 })).data.related.length, 3);
  assert.equal((await call("get_formula", { id: "../../etc/passwd" })).error.code, "invalid_input");
  const text = (await rpc("resources/read", { uri: "https://stoodfast.com/llms.txt" })).body.result.contents[0].text;
  assert.match(text, /^# Stoodfast/);
});

test("MCP modern era over HTTP: discover, per-request version, routing headers", async () => {
  const meta = { "io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {} };
  const headers = { "mcp-protocol-version": "2026-07-28" };
  const found = await rpc("server/discover", { _meta: meta }, { ...headers, "mcp-method": "server/discover" });
  assert.deepEqual(found.body.result.supportedVersions, ["2026-07-28"]);
  assert.equal(found.body.result.cacheScope, "public");
  const ok = await rpc("tools/call", { name: "get_accuracy", arguments: { id: "kepler" }, _meta: meta }, { ...headers, "mcp-method": "tools/call", "mcp-name": "get_accuracy" });
  assert.equal(ok.body.result.resultType, "complete");
  assert.equal(ok.body.result.structuredContent.data.status, "measured");
  const encoded = await rpc("tools/call", { name: "get_accuracy", arguments: { id: "kepler" }, _meta: meta }, { ...headers, "mcp-name": `=?base64?${btoa("get_accuracy")}?=` });
  assert.equal(encoded.status, 200);
  for (const bad of [{ ...headers, "mcp-method": "tools/list" }, { ...headers, "mcp-name": "get_formula" }, { "mcp-protocol-version": "2025-06-18" }]) {
    const r = await rpc("tools/call", { name: "get_accuracy", arguments: { id: "kepler" }, _meta: meta }, bad);
    assert.equal(r.status, 400);
    assert.equal(r.body.error.code, -32020);
  }
  const unsupported = await rpc("tools/list", { _meta: { ...meta, "io.modelcontextprotocol/protocolVersion": "2031-01-01" } });
  assert.equal(unsupported.body.error.code, -32022);
  assert.equal(decodeHeaderValue("=?base64?!!!?="), "=?base64?!!!?=");
  assert.equal(decodeHeaderValue(`=?base64?${btoa("x")}?=`), "x");
  assert.equal(decodeHeaderValue("=?base64?eA?="), null);                      // not canonical base64
});

test("the MCP endpoint refuses what it should", async () => {
  assert.equal((await handle(new Request(ORIGIN + "/mcp"))).status, 405);
  assert.equal((await handle(new Request(ORIGIN + "/mcp", { method: "DELETE" }))).status, 405);
  assert.equal((await handle(new Request(ORIGIN + "/mcp", { method: "POST", body: "{}", headers: { "content-type": "text/plain" } }))).status, 415);
  const parse = await post("/mcp", "this is not json");
  assert.equal(parse.status, 400);
  assert.equal((await parse.json() as any).error.code, -32700);
  assert.equal((await post("/mcp", JSON.stringify({ jsonrpc: "2.0", id: 1, method: "ping", params: { pad: "x".repeat(MAX_BODY_BYTES) } }))).status, 413);
  assert.equal((await post("/mcp", { jsonrpc: "2.0", id: 1, method: "ping" }, { "content-length": String(10 ** 9) })).status, 413);
  assert.equal((await post("/mcp", { jsonrpc: "2.0", id: 1, method: "ping" }, { "mcp-protocol-version": "1999-01-01" })).status, 400);
  assert.equal((await post("/mcp", [])).status, 400);
  assert.equal((await post("/mcp", Array.from({ length: 21 }, (_, i) => ({ jsonrpc: "2.0", id: i, method: "ping" })))).status, 400);
  const batch = await post("/mcp", [{ jsonrpc: "2.0", id: "a", method: "ping" }, { jsonrpc: "2.0", method: "notifications/initialized" }, { jsonrpc: "2.0", id: "b", method: "tools/list" }]);
  assert.deepEqual((await batch.json() as any[]).map((r) => r.id), ["a", "b"]);
  assert.equal((await post("/mcp", [{ jsonrpc: "2.0", method: "notifications/initialized" }])).status, 202);
  assert.equal((await rpc("tools/call", { name: "__proto__", arguments: {} })).body.error.code, -32602);
  assert.equal((await rpc("no/such/method")).body.error.code, -32601);
  const preflight = await handle(new Request(ORIGIN + "/mcp", { method: "OPTIONS", headers: { origin: "https://claude.ai", "access-control-request-method": "POST" } }));
  assert.equal(preflight.status, 204);
  assert.match(preflight.headers.get("access-control-allow-headers")!, /MCP-Protocol-Version/);
});

test("the same actions over plain HTTP + JSON", async () => {
  const found = await get("/v1/search_formulas?query=hall+factor&limit=2");
  assert.equal(found.status, 200);
  assert.equal(found.body.data.results[0].id, "hall-factor");
  assert.ok(found.body.data.results.every((h: any) => h.coverage === 1));          // every word of the query matches every result
  assert.equal((await get("/v1/search_formulas?query=friction+factor&limit=2")).body.data.results.length, 2);
  const absent = await get("/v1/search_formulas?query=Black-Scholes+option+price");
  assert.equal(absent.status, 200);
  assert.deepEqual(absent.body.data.results, []);
  assert.match(absent.body.data.note, /^Not in the Stoodfast library/);
  const audits = await get("/v1/get_claims?query=abramowitz+stegun+26.2.16");
  assert.equal(audits.body.data.claims[0].id, "as-26-2-16-normal-cdf");
  assert.equal(audits.body.data.claims[0].error_kind, "absolute");
  assert.ok(!String(audits.body.data.claims[0].results[0].proven_worst_error).includes("%"));
  assert.equal(found.headers.get("cache-control"), "public, max-age=300");
  assert.equal((await get("/v1/search?query=colebrook&limit=3")).body.data.results[0].id, "colebrook-friction-factor");  // the short name works too
  assert.equal((await get("/v1/get_formula?id=hall-factor&forms=text,latex")).body.data.exact_definition.pure.forms.latex.target.length > 10, true);
  const value = await get("/v1/evaluate_formula?id=hall-factor&inputs.S=0.0001&digits=12");
  assert.match(value.body.data.value, /^1\.06642586066/);
  const viaJson = await get("/v1/evaluate_formula?id=hall-factor&inputs=" + encodeURIComponent('{"S":"0.0001"}'));
  assert.equal(viaJson.body.data.form, "most_exact_formula");
  const posted = await post("/v1/get_accuracy", { id: "hall-factor" });
  assert.equal(posted.status, 200);
  assert.equal(posted.headers.get("cache-control"), "no-store");
  assert.equal((await posted.json() as any).data.status, "proven");
  for (const [path, status, code] of [["/v1/get_formula?id=no-such-formula", 404, "not_found"], ["/v1/get_formula?id=..%2F..%2Fetc%2Fpasswd", 400, "invalid_input"],
    ["/v1/get_formula", 400, "invalid_input"], ["/v1/get_formula?id=kepler&evil=1", 400, "invalid_input"], ["/v1/evaluate_formula?id=metals-lattice&inputs.T=1", 422, "refused"],
    ["/v1/evaluate_formula?id=hall-factor&inputs.eta=5", 422, "needs_mpmath"], ["/v1/drop_tables", 404, "not_found"]] as const) {
    const r = await get(path);
    assert.equal(r.status, status, path);
    assert.equal(r.body.error.code, code, path);
    assert.equal(r.headers.get("cache-control"), "no-store");
  }
  assert.equal((await handle(new Request(ORIGIN + "/v1/get_formula?id=kepler", { method: "PUT" }))).status, 405);
  const listing = await get("/v1");
  assert.deepEqual(listing.body.actions.map((a: any) => a.name), TOOLS);
  assert.equal(listing.body.license.data.spdx, "CC-BY-4.0");
});

test("a value outside double-precision range is answered by the decimal calculator, within its budget", async () => {
  const evaluate = async (body: unknown): Promise<any> => {
    const response = await post("/v1/evaluate_formula", body);
    return { status: response.status, body: await response.json() };
  };
  // beyond 1.8e308: answered in decimal arithmetic, 15 digits, and labelled as computed
  const big = await evaluate({ id: "kepler", inputs: { a: "1e308", M: "1.989e30", m: "5.972e24" } });
  assert.equal(big.status, 200);
  assert.equal(big.body.data.value, "5.45329463810407e+452");
  assert.equal(big.body.data.backend, "decimal");
  assert.equal(big.body.data.digits, 15);
  assert.equal(big.body.data.certainty, "computed, not proven");
  assert.deepEqual(big.body.data.working_precision_digits, [21, 31]);
  assert.ok(!("value_float" in big.body.data) && big.body.data.self_check.passed === true && big.body.data.work_units < 800);
  // digits lost to cancellation come back
  const lost = await evaluate({ id: "blackbody", inputs: { nu: "1e4", T: "3000" } });
  assert.ok(lost.body.data.value.startsWith("9.2170751227049") && lost.body.data.backend === "decimal", JSON.stringify(lost.body.data.value));
  // an ordinary value is still double precision: no extra work for extra digits on this host
  const plain = await evaluate({ id: "kepler", inputs: { a: "1.496e11", M: "1.989e30", m: "5.972e24" } });
  assert.equal(plain.body.data.backend, "float64");
  // more work than the budget allows: the refusal it had, pointing to the Python package
  const heavy = await evaluate({ id: "faxen-lamm-sedimentation-boundary", inputs: { r: "0.06568421052631579", r_m: "0.061", s: "1e-11", w: "7000.0", D: "1e-10", t: "20000.0" } });
  assert.equal(heavy.status, 422);
  assert.equal(heavy.body.error.code, "needs_mpmath");
  assert.equal(heavy.body.error.details.reason, "underflow");
  assert.match(heavy.body.error.hint, /stoodfast\[mpmath,arb\]/);
  // proven digits are the Python package's
  const proven = await evaluate({ id: "kepler", inputs: { a: "1e308", M: "1.989e30", m: "5.972e24" }, proven: true });
  assert.equal(proven.status, 422);
  assert.equal(proven.body.error.details.reason, "no ball arithmetic here");
  assert.match(proven.body.error.hint, /stoodfast\[arb\]/);
  const viaQuery = await get("/v1/evaluate_formula?id=kepler&inputs.a=1e308&inputs.M=1.989e30&inputs.m=5.972e24&proven=true");
  assert.equal(viaQuery.body.error.details.reason, "no ball arithmetic here");
});

test("discovery documents and the front page", async () => {
  for (const path of ["/.well-known/mcp.json", "/.well-known/mcp/server-card.json"]) {
    const card = (await get(path)).body;
    assert.deepEqual(card, serverCard(ORIGIN));
    assert.equal(card.transport.url, ORIGIN + "/mcp");
    assert.equal(card.authentication.required, false);
    assert.deepEqual(card.tools.map((t: any) => t.name), TOOLS);
    assert.equal(card.license.data, "CC-BY-4.0");
  }
  const address = readFileSync(ROOT + "listings/connector-url.txt", "utf8").trim();
  for (const file of ["listings/well-known/mcp.json", "site-files/.well-known/mcp.json", "site-files/.well-known/mcp/server-card.json"]) {
    assert.deepEqual(JSON.parse(readFileSync(ROOT + file, "utf8")), serverCard(address), `${file} is out of date: run scripts/set_connector_url.py`);
  }
  assert.equal(JSON.parse(readFileSync(ROOT + "listings/mcp-registry/server.json", "utf8")).remotes[0].url, address + "/mcp");
  assert.equal(JSON.parse(readFileSync(ROOT + "openapi/openapi-connector.json", "utf8")).servers[0].url, address);
  assert.equal((await get("/openapi.json")).body.openapi, "3.1.0");
  assert.deepEqual((await get("/health")).body.ok, true);
  const front = await get("/");
  assert.match(front.body, /read-only/);
  assert.match(front.body, /CC-BY-4\.0/);
  assert.match(front.body, /Stoodfast \(stoodfast\.com\), by Mark Hallam/);
  assert.equal(front.headers.get("x-content-type-options"), "nosniff");
  assert.equal((await get("/nope")).status, 404);
  assert.equal((await get("/v1/")).status, 200);
});

test("upstream requests: only stoodfast.com paths, cached, never the caller's headers", async () => {
  const seen: { url: string; init?: RequestInit }[] = [];
  const spy = fakeSite();
  const spied = createHandler({ fetch: ((url: any, init?: RequestInit) => { seen.push({ url: String(url), init }); return spy.fetch(url, init); }) as typeof fetch });
  const ask = () => spied(new Request(ORIGIN + "/v1/get_accuracy?id=hall-factor", { headers: { cookie: "session=secret", authorization: "Bearer secret", "x-forwarded-for": "203.0.113.9" } }));
  await ask();
  const first = seen.length;
  await ask();
  await ask();
  assert.equal(seen.length, first, "repeat requests are answered from the in-memory cache");
  for (const s of seen) {
    assert.ok(s.url.startsWith("https://stoodfast.com/"), s.url);
    assert.deepEqual(Object.keys(s.init?.headers ?? {}), ["Accept"]);
    assert.ok(!JSON.stringify(s.init ?? {}).includes("secret"));
  }
  assert.ok(seen.map((s) => s.url).includes("https://stoodfast.com/formulas/hall-factor.json"));
  // every action, cold: small files only, and well inside the 50 requests a free Worker may make per call
  for (const [action, query] of [["search_formulas", "query=friction+factor+pipe&limit=15"], ["search_formulas", "status=proven"], ["search_formulas", "field=fluids&status=exact"],
    ["search_formulas", "symbol=r_H"], ["get_formula", "id=hall-factor"], ["get_accuracy", "id=colebrook-friction-factor"], ["get_claims", ""], ["get_claims", "id=peters-mandel"],
    ["get_claims", "id=colebrook-friction-factor"], ["cite_formula", "id=hall-factor"], ["related_formulas", "id=hall-factor"], ["evaluate_formula", "id=hall-factor&inputs.S=0.0001"]]) {
    seen.length = 0;
    const cold = createHandler({ fetch: ((url: any, init?: RequestInit) => { seen.push({ url: String(url), init }); return spy.fetch(url, init); }) as typeof fetch });
    const response = await cold(new Request(`${ORIGIN}/v1/${action}?${query}`));
    assert.equal(response.status, 200, `${action}?${query}`);
    assert.ok(seen.length <= 45, `${action}?${query} made ${seen.length} upstream requests`);
    const large = seen.filter((s) => /catalog\.json|published-claims\.json|graph\.json|all\.json|compact\.json|manifest\.json/.test(s.url));
    assert.deepEqual(large, [], `${action}?${query} downloaded a large file`);
  }
});

test("when the site is down the answer says so; nothing is invented", async () => {
  const down = createHandler({ fetch: (async () => { throw new TypeError("network down"); }) as typeof fetch });
  const r = await down(new Request(ORIGIN + "/v1/get_accuracy?id=hall-factor"));
  assert.equal(r.status, 502);
  assert.equal((await r.json() as any).error.code, "unavailable");
});

test("query strings map to arguments by the action's schema", () => {
  const action = (SPEC.actions as any[]).find((a) => a.name === "evaluate_formula");
  assert.deepEqual(argsFromQuery(action, new URLSearchParams("id=x&inputs.a=1&inputs.b=2e3&digits=12")), { id: "x", inputs: { a: "1", b: "2e3" }, digits: "12" });
  const getAction = (SPEC.actions as any[]).find((a) => a.name === "get_formula");
  assert.deepEqual(argsFromQuery(getAction, new URLSearchParams("id=x&forms=text,latex&forms=python")), { id: "x", forms: ["text", "latex", "python"] });
});

test("plain http is sent on to https, and https answers say so for next time", async () => {
  for (const [method, path] of [["GET", "/v1/search_formulas?query=hall+factor"], ["POST", "/mcp"], ["GET", "/"]] as const) {
    const plain = await handle(new Request(ORIGIN.replace("https:", "http:") + path, { method, ...(method === "POST" ? { body: "{}", headers: { "content-type": "application/json" } } : {}) }));
    assert.equal(plain.status, 308, path);                           // 308 keeps the method and the body
    assert.equal(plain.headers.get("location"), ORIGIN + path);
    assert.equal(await plain.text(), "");                           // no data over plain http
  }
  const secure = await handle(new Request(ORIGIN + "/health"));
  assert.equal(secure.status, 200);
  assert.equal(secure.headers.get("strict-transport-security"), "max-age=31536000");
  assert.equal((await handle(new Request(ORIGIN + "/v1/get_formula?id=no-such-formula"))).headers.get("strict-transport-security"), "max-age=31536000");
  // a developer's own machine is exempt (wrangler dev serves plain http on localhost)
  const local = await handle(new Request("http://127.0.0.1:8791/health"));
  assert.equal(local.status, 200);
  assert.equal(local.headers.get("strict-transport-security"), null);
});

test("names of the site's own files are not ids, and nothing is fetched for them", async () => {
  const before = site.requests.length;
  for (const id of ["index", "catalog", "all", "compact", "graph", "lookup"]) {
    for (const action of ["get_formula", "get_accuracy", "get_claims", "cite_formula", "related_formulas"]) {
      const r = await get(`/v1/${action}?id=${id}`);
      assert.equal(r.status, 404, `${action} ${id}`);
      assert.equal(r.body.error.code, "not_found");
      assert.match(r.body.error.message, /no formula or audit has the id/);
    }
  }
  assert.equal(site.requests.length, before);
});
