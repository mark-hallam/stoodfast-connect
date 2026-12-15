// How much processor time does one request to the connector cost?
//
//   node scripts/measure-cpu.ts record <file>   run every scenario once against the live site and save the
//                                                 upstream answers to <file> (so measuring needs no network)
//   node scripts/measure-cpu.ts run <file>       measure: each scenario in fresh processes (cold code, empty
//                                                 caches, as in a new isolate), then repeated on a warm one
//   EXTRA_SCENARIOS=<json> ...                    measure these evaluations in place of the built-in list: a JSON
//                                                 list of {name, id, form, inputs} (js/scripts/check-corpus.ts
//                                                 --points writes one: the points double precision refuses)
//   WIDE=off ...                                  the connector without its decimal calculator (to compare)
//   PROVEN=off ...                                the connector without its proving calculator (to compare)
// Processor time on Cloudflare's own hardware: scripts/measure-live.ts.
//
// What is measured, from the call of the handler to the end of reading its response, with upstream answers
// served from memory (waiting for the network costs no CPU time on Workers, and none here):
//   thread  CPU time of the JavaScript thread: the closest match to what Workers counts;
//   process CPU time of the whole process (also garbage-collection and hashing threads): an upper bound.
// Before the measured call, the runtime's own machinery (Request, Response, hashing, decoding) is used once on
// dummy data, because in Workers those are native and ready; the connector's own code is still cold.
// Numbers are for this machine; a Worker's CPU may be slower, so compare with a margin, not to the millisecond.
import { spawnSync } from "node:child_process";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { createHandler, HOSTED_FUEL, warmUp } from "../src/handler.ts";
import { Prover } from "../../js/src/arb.ts";
import { parse } from "../../js/src/evaluate.ts";
import { warmUpWide } from "../../js/src/wide.ts";

const ORIGIN = "https://connector.example";
const rpc = (method: string, params?: unknown) => ({ method: "POST", path: "/mcp", body: { jsonrpc: "2.0", id: 1, method, ...(params ? { params } : {}) } });
const tool = (name: string, args: unknown) => rpc("tools/call", { name, arguments: args });
const SCENARIOS: { name: string; method: string; path: string; body?: unknown }[] = [
  { name: "MCP initialize", ...rpc("initialize", { protocolVersion: "2025-06-18", capabilities: {}, clientInfo: { name: "m", version: "0" } }) },
  { name: "MCP tools/list", ...rpc("tools/list") },
  { name: "search: two words (10 results)", ...tool("search_formulas", { query: "hall factor" }) },
  { name: "search: four words, 15 results (the most)", ...tool("search_formulas", { query: "friction factor pipe flow", limit: 15 }) },
  { name: "search: by symbol", ...tool("search_formulas", { symbol: "r_H" }) },
  { name: "search: field + status", ...tool("search_formulas", { field: "fluids", status: "exact", limit: 10 }) },
  { name: "search: status only (reads the title lists)", ...tool("search_formulas", { status: "proven" }) },
  { name: "search: words + status", ...tool("search_formulas", { query: "thermal conductivity", status: "exact" }) },
  { name: "get_formula (summary)", ...tool("get_formula", { id: "hall-factor" }) },
  { name: "get_formula (full, the largest record)", ...tool("get_formula", { id: "LARGEST", detail: "full" }) },
  { name: "get_accuracy (with linked audits)", ...tool("get_accuracy", { id: "colebrook-friction-factor" }) },
  { name: "get_claims (list: all 142, five index parts)", ...tool("get_claims", {}) },
  { name: "get_claims (one audit)", ...tool("get_claims", { id: "colebrook-swamee-jain" }) },
  { name: "get_claims (one audit, absolute error)", ...tool("get_claims", { id: "as-17-3-36-elliptic-e" }) },
  { name: "claim search: one handbook word (30 audits)", ...tool("get_claims", { query: "abramowitz" }) },
  { name: "claim search: three words (abramowitz stegun 26.2.16)", ...tool("get_claims", { query: "abramowitz stegun 26.2.16" }) },
  { name: "claim search: words across all parts (the most fetches)", ...tool("get_claims", { query: "approximation formula error zwick wheeler elliptic" }) },
  { name: "claim search: nothing found", ...tool("get_claims", { query: "qqzzx flumph" }) },
  { name: "claim search: one word matches no audit (near matches)", ...tool("get_claims", { query: "abramowitz stegun 7.1.26" }) },
  { name: "get_claims (a formula with 8 audits)", ...tool("get_claims", { id: "colebrook-friction-factor" }) },
  { name: "get_claims (a formula with 8 audits, full)", ...tool("get_claims", { id: "colebrook-friction-factor", detail: "full" }) },
  { name: "HTTP GET /v1/get_claims?query=abramowitz", method: "GET", path: "/v1/get_claims?query=abramowitz" },
  { name: "search: not in the library (four words)", ...tool("search_formulas", { query: "Black-Scholes option price" }) },
  { name: "search: one word wrong, near matches", ...tool("search_formulas", { query: "Colbrook friction factor" }) },
  { name: "search: eight words (the most looked up)", ...tool("search_formulas", { query: "colebrook friction factor turbulent pipe flow rough smooth transition" }) },
  { name: "cite_formula", ...tool("cite_formula", { id: "hall-factor" }) },
  { name: "related_formulas", ...tool("related_formulas", { id: "hall-factor" }) },
  { name: "evaluate: closed form", ...tool("evaluate_formula", { id: "hall-factor", inputs: { S: "0.0001" } }) },
  { name: "evaluate: root finding", ...tool("evaluate_formula", { id: "colebrook-friction-factor", inputs: { Re: 1e5, r: 1e-4 } }) },
  { name: "evaluate: a value below double-precision range (refusal)", ...tool("evaluate_formula", { id: "faxen-lamm-sedimentation-boundary", inputs: { r: "0.06568421052631579", r_m: "0.061", s: "1e-11", w: "7000.0", D: "1e-10", t: "20000.0" } }) },
  { name: "evaluate: a value beyond double-precision range (refusal)", ...tool("evaluate_formula", { id: "kepler", inputs: { a: 1e308, M: "1.989e30", m: "5.972e24" } }) },
  { name: "evaluate: digits lost to cancellation (6 shown)", ...tool("evaluate_formula", { id: "blackbody", inputs: { nu: "1e4", T: "3000" } }) },
  { name: "evaluate: an approximating formula (note beside the value)", ...tool("evaluate_formula", { id: "haaland-friction-factor", inputs: { Re: "1e5", eps_D: "1e-4" } }) },
  { name: "evaluate: an integral over the step budget (refusal)", ...tool("evaluate_formula", { id: "debye-heat-capacity", inputs: { T: 2, Theta: 100 } }) },
  { name: "evaluate: a heavier integral (refusal)", ...tool("evaluate_formula", { id: "REFUSED", inputs: {} }) },
  { name: "HTTP GET /v1/search_formulas", method: "GET", path: "/v1/search_formulas?query=colebrook" },
  { name: "HTTP GET /.well-known/mcp.json", method: "GET", path: "/.well-known/mcp.json" },
];

if (process.env.EXTRA_SCENARIOS) {
  const extra: { name?: string; id: string; form: string; inputs: unknown; before?: string }[] = JSON.parse(readFileSync(process.env.EXTRA_SCENARIOS, "utf8"));
  SCENARIOS.length = 0;
  for (const e of extra) SCENARIOS.push({ name: e.name ?? `${e.id}/${e.form} (double precision: ${e.before})`, ...tool("evaluate_formula", { id: e.id, form: e.form, inputs: e.inputs }) });
}
const wide = process.env.WIDE === "off" ? { wide: false } : process.env.WIDE ? JSON.parse(process.env.WIDE) : undefined;   // WIDE='{"wideBudget":1000}' tries other settings
const [mode, file, indexArg] = process.argv.slice(2);
const largest = process.env.LARGEST_RECORD ?? "hall-factor";
const request = (s: (typeof SCENARIOS)[number]) => new Request(ORIGIN + s.path, {
  method: s.method,
  headers: s.body ? { "content-type": "application/json", accept: "application/json, text/event-stream" } : {},
  body: s.body ? JSON.stringify(s.body).replace("LARGEST", largest)
    // a heavy integral over the step budget: kane-band-seebeck at its first test point
    .replace('{"id":"REFUSED","inputs":{}}', '{"id":"kane-band-seebeck","inputs":{"eta":"-10.0","b_K":"0.0005"}}') : undefined,
});
const cpuMs = (since: NodeJS.CpuUsage) => { const d = process.cpuUsage(since); return (d.user + d.system) / 1000; };
const threadUsage = (): NodeJS.CpuUsage => ((process as any).threadCpuUsage ? (process as any).threadCpuUsage() : process.cpuUsage());
const threadMs = (since: NodeJS.CpuUsage) => { const now = threadUsage(); return (now.user - since.user + now.system - since.system) / 1000; };
const median = (xs: number[]) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)];

if (mode === "record") {
  const saved: Record<string, string | null> = {};
  const recording = (async (input: any, init: any) => {
    const response = await fetch(input, init);
    const bytes = new Uint8Array(await response.arrayBuffer());
    saved[String(input)] = response.status === 200 ? Buffer.from(bytes).toString("base64") : null;
    return new Response(response.status === 200 ? bytes : null, { status: response.status });
  }) as typeof fetch;
  const handle = createHandler({ fetch: recording, evalTimeLimitMs: 5000, evalMaxSteps: 5000, wide });
  for (const s of SCENARIOS) {
    const r = await handle(request(s));
    const text = await r.text();
    if ((r.status !== 200 || text.includes('"ok":false')) && !process.env.EXTRA_SCENARIOS) console.error(`warning: ${s.name} -> ${r.status} ${text.slice(0, 200)}`);
  }
  writeFileSync(file, JSON.stringify(saved));
  console.log(`saved ${Object.keys(saved).length} upstream answers to ${file}`);
} else if (mode === "one") {
  const saved: Record<string, string | null> = JSON.parse(readFileSync(file, "utf8"));
  const bodies = new Map(Object.entries(saved).map(([url, b64]) => [url, b64 === null ? null : new Uint8Array(Buffer.from(b64, "base64"))]));
  let fetched = 0, bytes = 0;
  const fromMemory = (async (input: any) => {
    const body = bodies.get(String(input));
    fetched++;
    if (body === undefined || body === null) return new Response(null, { status: 404 });
    bytes += body.byteLength;
    return new Response(body, { status: 200 });
  }) as typeof fetch;
  const s = SCENARIOS[Number(indexArg)];
  // Use the runtime's own machinery once, on dummy data, then let background work settle.
  await new Response(new TextEncoder().encode('{"a":[1,2,3]}')).arrayBuffer();
  await (await new Request("https://dummy.example/x", { method: "POST", body: "{}", headers: { "content-type": "application/json" } }).text());
  await crypto.subtle.digest("SHA-256", new Uint8Array(1000));
  new TextDecoder().decode(new Uint8Array(10)); new URL("https://dummy.example/a?b=c"); JSON.parse('{"a":1}');
  const dummy = new AbortController(); clearTimeout(setTimeout(() => dummy.abort(), 1000)); new Headers({ a: "b" }).get("a"); new Date().toISOString();
  await Promise.all([1, 2, 3].map((x) => Promise.resolve(x)));
  await new Promise((resolve) => setTimeout(resolve, 300));
  // The Worker runs its calculators once while it starts (worker/src/index.ts, outside any request): so does this.
  const prover = process.env.PROVEN === "off" ? undefined : new Prover(new WebAssembly.Module(readFileSync(new URL("../../wasm/dist/stoodfast-arb.wasm", import.meta.url))), { fuel: HOSTED_FUEL });
  if (process.env.WARM !== "off") { warmUpWide(parse); prover?.warmUp(parse); await warmUp(prover); }
  const handle = createHandler({ prover, fetch: fromMemory, evalTimeLimitMs: 5000, evalMaxSteps: Number(process.env.EVAL_MAX_STEPS ?? "5000"), wide });
  const since = process.cpuUsage(), sinceThread = threadUsage();
  const response = await handle(request(s));
  const text = await response.text();
  const cold = cpuMs(since), coldThread = threadMs(sinceThread);
  const coldFetches = fetched, coldBytes = bytes;
  const warm: number[] = [];
  for (let i = 0; i < 30; i++) {
    const t = threadUsage();
    await (await handle(request(s))).text();
    warm.push(threadMs(t));
  }
  console.log(JSON.stringify({ status: response.status, ok: !text.includes('"ok":false'), cold, coldThread, warm: median(warm), fetches: coldFetches, kB: Math.round(coldBytes / 1024), response_kB: Math.round(text.length / 1024) }));
} else if (mode === "run") {
  const self = fileURLToPath(import.meta.url);
  const rows = SCENARIOS.map((s, i) => {
    const runs = Array.from({ length: 7 }, () => JSON.parse(spawnSync(process.execPath, [self, "one", file, String(i)], { encoding: "utf8", env: process.env }).stdout.trim().split("\n").pop()!));
    return { scenario: s.name, ok: runs.every((r) => r.status === 200 && (r.ok || s.name.includes("refus"))), answered: runs.every((r) => r.ok), upstream_fetches: runs[0].fetches, upstream_kB: runs[0].kB, response_kB: runs[0].response_kB,
      cold_thread_ms_median: Number(median(runs.map((r) => r.coldThread)).toFixed(2)), cold_thread_ms_max: Number(Math.max(...runs.map((r) => r.coldThread)).toFixed(2)),
      cold_process_ms_median: Number(median(runs.map((r) => r.cold)).toFixed(2)), warm_thread_ms: Number(median(runs.map((r) => r.warm)).toFixed(2)) };
  });
  console.log(JSON.stringify({ node: process.version, platform: `${process.platform} ${process.arch}`, thread_cpu: !!(process as any).threadCpuUsage, note: "CPU time around one request; cold = fresh process, cold code, empty caches", rows }, null, 1));
} else {
  console.error("usage: node scripts/measure-cpu.ts record <file> | run <file>");
  process.exit(2);
}
