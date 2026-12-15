// What does a request cost on Cloudflare's own hardware? Deploys nothing by itself: it drives the separate test Worker
// of wrangler.measure.toml and reads the processor time Cloudflare reports for each request (`wrangler tail`).
//
//   npx wrangler deploy --config wrangler.measure.toml
//   node scripts/measure-live.ts <out.json> [warm rounds, default 12] [cold rounds, default 3]
//   npx wrangler delete --config wrangler.measure.toml            always: the test Worker must not stay
//
// Cold: the first request of an isolate (the answer's x-isolate-request header says 1); the test Worker is deployed again
// and again to get new ones. Warm: every later request, the first time an isolate meets the formula included. Cloudflare
// reports whole milliseconds. Anything it stopped shows as the outcome exceededCpu. `wrangler tail` leaves some requests
// out when there are many; those are counted as not seen.
import { spawn, spawnSync } from "node:child_process";
import { Resolver } from "node:dns/promises";
import { writeFileSync } from "node:fs";
import { Agent, request } from "node:https";

const ORIGIN = process.env.MEASURE_ORIGIN ?? "https://mcp-test.stoodfast.com";
const CONFIG = "wrangler.measure.toml";
type Case = { group: string; name: string; digits?: number; args: Record<string, unknown> };
const evaluate = (group: string, id: string, form: string, inputs: Record<string, unknown>): Case[] =>
  [15, 30].map((digits) => ({ group, name: `${id}/${form}`, digits, args: { id, form, inputs, digits } }));
import { LIVE_CASES } from "./measure-cases.ts";
const CASES: Case[] = LIVE_CASES.flatMap(([group, id, form, inputs]) => evaluate(group, id, form, inputs));

const [out, warmArg, coldArg] = process.argv.slice(2);
if (!out) { console.error("usage: node scripts/measure-live.ts <out.json> [warm rounds] [cold rounds]"); process.exit(2); }
const warmRounds = Number(warmArg ?? 12), coldRounds = Number(coldArg ?? 3);
// A new address may not be known to this machine's own name server yet: ask a public one.
const resolver = new Resolver();
resolver.setServers(["1.1.1.1"]);
const [address] = await resolver.resolve4(new URL(ORIGIN).hostname);
const kept = new Agent({ keepAlive: true });
const post = (url: string, body: string, agent: Agent | undefined) => new Promise<{ status: number; header: (n: string) => string; text: string }>((done, failed) => {
  const r = request(url, { method: "POST", agent, headers: { "content-type": "application/json", "content-length": Buffer.byteLength(body) },
    lookup: (_host, options, reply: any) => options.all ? reply(null, [{ address, family: 4 }]) : reply(null, address, 4) }, (response) => {
    let text = "";
    response.setEncoding("utf8").on("data", (d) => { text += d; }).on("end", () => done({ status: response.statusCode ?? 0, header: (n) => String(response.headers[n] ?? ""), text }));
  });
  r.on("error", failed).end(body);
});
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

// ---- what Cloudflare reports, by the tag each request carries in its address
const seen = new Map<string, { cpu: number; wall: number; outcome: string }>();
let tail = spawn("npx", ["wrangler", "tail", "stoodfast-connector-test", "--format", "json"], { stdio: ["ignore", "pipe", "inherit"] });
let buffer = "";
function listen(stream: NodeJS.ReadableStream): void {
  stream.on("data", (d) => {
    buffer += d;
    for (;;) {                                                       // events are pretty-printed JSON objects, one after another
      const end = buffer.indexOf("\n}");
      if (end < 0) return;
      const start = buffer.indexOf("{");
      let event: any;
      try { event = JSON.parse(buffer.slice(start, end + 2)); } catch { event = null; }
      buffer = buffer.slice(end + 2);
      const tag = /[?&]m=([\w-]+)/.exec(event?.event?.request?.url ?? "")?.[1];
      if (tag) seen.set(tag, { cpu: event.cpuTime, wall: event.wallTime, outcome: event.outcome });
    }
  });
}
listen(tail.stdout!);
await wait(6000);

type Row = { tag: string; group: string; name: string; digits?: number; kind: "cold" | "warm"; status: number; isolateRequest: number; starts: string; certainty: string; backend: string; why?: string };
const rows: Row[] = [];
let serial = 0;
async function send(c: Case, kind: "cold" | "warm"): Promise<Row> {
  const tag = `${kind}-${++serial}`;
  const response = await post(`${ORIGIN}/v1/evaluate_formula?m=${tag}`, JSON.stringify(c.args), kind === "warm" ? kept : new Agent());
  const text = response.text;
  let body: any = {};
  try { body = JSON.parse(text); } catch { body = { error: { code: text.slice(0, 80) } }; }
  const row: Row = { tag, group: c.group, name: c.name, digits: c.digits, kind, status: response.status, isolateRequest: Number(response.header("x-isolate-request") || 0),
    starts: response.header("x-engine-starts"), certainty: body.data?.certainty ?? `refused: ${body.error?.code}`, backend: body.data?.backend ?? "", why: body.data?.not_proven_because };
  rows.push(row);
  if (process.env.VERBOSE) console.error(JSON.stringify(row));
  return row;
}
// wait until the tail really delivers
for (let i = 0; i < 20 && !seen.has("warm-" + serial); i++) { await send(CASES[0], "warm"); await wait(2500); }
rows.length = 0;
const coldSeen = (c: Case) => rows.filter((r) => r.name === c.name && r.digits === c.digits && r.isolateRequest === 1 && seen.has(r.tag)).length;
for (let deploys = 0; coldRounds > 0 && deploys < CASES.length * coldRounds; deploys++) {
  const needy = CASES.filter((c) => coldSeen(c) < coldRounds).sort((a, b) => coldSeen(a) - coldSeen(b));
  if (!needy.length) break;
  const d = spawnSync("npx", ["wrangler", "deploy", "--config", CONFIG, "--var", `MEASURE_ROUND:${Date.now()}`], { encoding: "utf8" });
  if (d.status !== 0) { console.error(d.stderr.slice(-400)); await wait(5000); continue; }
  await wait(2000);
  let misses = 0;
  for (const c of needy) {                                           // each on a new connection, which often meets another machine
    const row = await send(c, "cold");
    misses = row.isolateRequest === 1 ? 0 : misses + 1;
    if (misses >= 3) break;
    await wait(150);
  }
  await wait(1500);
  console.error(`deploy ${deploys + 1}: ${CASES.filter((c) => coldSeen(c) >= coldRounds).length} of ${CASES.length} have ${coldRounds} cold runs`);
}
for (let round = 0; round < warmRounds; round++) for (const c of CASES) { await send(c, "warm"); await wait(60); }
await wait(8000);
tail.kill();

const all = rows.map((r) => ({ ...r, ...seen.get(r.tag) }));
const median = (xs: number[]) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)];
const summary = CASES.map((c) => {
  const mine = all.filter((r) => r.name === c.name && r.digits === c.digits && r.cpu !== undefined);
  const cold = mine.filter((r) => r.isolateRequest === 1), warm = mine.filter((r) => r.isolateRequest > 1);
  return { group: c.group, name: c.name, digits: c.digits, certainty: [...new Set(all.filter((r) => r.name === c.name && r.digits === c.digits).map((r) => r.certainty + (r.backend ? ` (${r.backend})` : "")))].join(" | "),
    cold_runs: cold.length, cold_median: median(cold.map((r) => r.cpu!)), cold_worst: Math.max(...cold.map((r) => r.cpu!)),
    warm_runs: warm.length, warm_median: median(warm.map((r) => r.cpu!)), warm_worst: Math.max(...warm.map((r) => r.cpu!)) };
});
const outcomes: Record<string, number> = {};
for (const r of all) outcomes[r.outcome ?? "not seen in the tail"] = (outcomes[r.outcome ?? "not seen in the tail"] ?? 0) + 1;
writeFileSync(out, JSON.stringify({ origin: ORIGIN, at: new Date().toISOString(), outcomes, summary, requests: all }, null, 1));
for (const s of summary) console.log(`${s.group} | ${s.name} | ${s.digits} | ${s.certainty} | cold ${s.cold_median}/${s.cold_worst} (${s.cold_runs}) | warm ${s.warm_median}/${s.warm_worst} (${s.warm_runs})`);
console.log(outcomes);
process.exit(0);
