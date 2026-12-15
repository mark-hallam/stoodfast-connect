// What does a request cost on Cloudflare's own hardware? Deploys nothing by itself: it drives the separate test Worker
// of wrangler.measure.toml and reads the processor time Cloudflare reports for each request (`wrangler tail`).
//
//   npx wrangler deploy --config wrangler.measure.toml
//   node scripts/measure-live.ts <out.json> [warm rounds, default 12] [cold rounds, default 3]
//   npx wrangler delete --config wrangler.measure.toml            always: the test Worker must not stay
//
// Cold: each cold round deploys the test Worker again, so that its next request meets a new isolate (the answer's
// x-isolate-request header says 1), and sends one request. Warm: the same request repeated. Anything Cloudflare stopped
// shows as the outcome exceededCpu.
import { spawn, spawnSync } from "node:child_process";
import { writeFileSync } from "node:fs";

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
  const response = await fetch(`${ORIGIN}/v1/evaluate_formula?m=${tag}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(c.args) });
  const text = await response.text();
  let body: any = {};
  try { body = JSON.parse(text); } catch { body = { error: { code: text.slice(0, 80) } }; }
  const row: Row = { tag, group: c.group, name: c.name, digits: c.digits, kind, status: response.status, isolateRequest: Number(response.headers.get("x-isolate-request") ?? 0),
    starts: response.headers.get("x-engine-starts") ?? "", certainty: body.data?.certainty ?? `refused: ${body.error?.code}`, backend: body.data?.backend ?? "", why: body.data?.not_proven_because };
  rows.push(row);
  return row;
}
for (let round = 0; round < coldRounds; round++) {
  for (const c of CASES) {
    const d = spawnSync("npx", ["wrangler", "deploy", "--config", CONFIG, "--var", `MEASURE_ROUND:${Date.now()}`], { encoding: "utf8" });
    if (d.status !== 0) { console.error(d.stderr.slice(-400)); continue; }
    await wait(2500);
    const row = await send(c, "cold");
    console.error(`cold ${round + 1} ${c.name} ${c.digits}: request ${row.isolateRequest} of its isolate, ${row.certainty}`);
  }
}
for (let round = 0; round < warmRounds; round++) for (const c of CASES) { await send(c, "warm"); await wait(120); }
await wait(8000);
tail.kill();

const all = rows.map((r) => ({ ...r, ...seen.get(r.tag) }));
const median = (xs: number[]) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)];
const summary = CASES.map((c) => {
  const of = (kind: string) => all.filter((r) => r.name === c.name && r.digits === c.digits && r.kind === kind && r.cpu !== undefined);
  const cold = of("cold").filter((r) => r.isolateRequest === 1), warm = [...of("warm"), ...of("cold").filter((r) => r.isolateRequest > 20)];
  return { group: c.group, name: c.name, digits: c.digits, certainty: [...new Set(all.filter((r) => r.name === c.name && r.digits === c.digits).map((r) => r.certainty + (r.backend ? ` (${r.backend})` : "")))].join(" | "),
    cold_runs: cold.length, cold_median: median(cold.map((r) => r.cpu!)), cold_worst: Math.max(...cold.map((r) => r.cpu!)),
    warm_runs: warm.length, warm_median: median(warm.map((r) => r.cpu!)), warm_worst: Math.max(...warm.map((r) => r.cpu!)) };
});
const outcomes: Record<string, number> = {};
for (const r of all) outcomes[r.outcome ?? "not seen in the tail"] = (outcomes[r.outcome ?? "not seen in the tail"] ?? 0) + 1;
writeFileSync(out, JSON.stringify({ origin: ORIGIN, at: new Date().toISOString(), outcomes, summary, requests: all }, null, 1));
console.table(summary);
console.log(outcomes);
process.exit(0);
