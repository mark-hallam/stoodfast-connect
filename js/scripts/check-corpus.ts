// Evaluate every pure form in the library with the float64 evaluator and compare with the
// record's own test values. Usage:
//   unzip -q ../python/src/stoodfast/data/snapshot.zip -d /tmp/stoodfast-site
//   node scripts/check-corpus.ts /tmp/stoodfast-site
// Prints a JSON summary: how many forms are reproduced, and why the others are not answered.
import { readFile } from "node:fs/promises";
import { Library } from "../src/actions.ts";

const dir = process.argv[2];
if (!dir) { console.error("usage: node scripts/check-corpus.ts <unzipped snapshot directory>"); process.exit(2); }
const fetchFromDisk = (async (input: RequestInfo | URL) => {
  const path = new URL(String(input)).pathname.replace(/^\//, "");
  try { return new Response(await readFile(`${dir}/${path}`)); } catch { return new Response("", { status: 404 }); }
}) as typeof fetch;

const lib = new Library({ fetch: fetchFromDisk, maxEntries: 5000, evalTimeLimitMs: Number(process.argv[3] ?? 2000) });
const catalog = JSON.parse(await readFile(`${dir}/formulas/catalog.json`, "utf8"));
const outcomes: Record<string, number> = {};
const stepCounts: number[] = [];
const needs: Record<string, number> = {};
let forms = 0;
const started = Date.now();
for (const id of Object.keys(catalog.formulas).sort()) {
  let record: any;
  try { record = JSON.parse(await readFile(`${dir}/formulas/${id}.json`, "utf8")); } catch { continue; }
  for (const [form, part] of [["exact", "exact_definition"], ["most_exact", "most_exact_formula"]]) {
    const p = record.pure?.[part];
    if (!p?.python?.target || !p.test_values?.length) continue;
    forms++;
    const r: any = await lib.run("evaluate_formula", { id, form, inputs: p.test_values[0].at, digits: 12 });
    const key = r.ok ? (r.data.self_check.reduced_to_digits ? "ok_reduced_digits" : "ok") : r.error.code;
    if (r.ok) stepCounts.push(r.data.steps);
    outcomes[key] = (outcomes[key] ?? 0) + 1;
    if (!r.ok && r.error.code === "needs_mpmath") {
      const fn = /mp\.(\w+)/.exec(r.error.message)?.[1] ?? "?";
      needs[fn] = (needs[fn] ?? 0) + 1;
    }
  }
}
const ok = (outcomes.ok ?? 0) + (outcomes.ok_reduced_digits ?? 0);
stepCounts.sort((a, b) => a - b);
const within = (budget: number) => stepCounts.filter((n) => n <= budget).length;
const steps = { median: stepCounts[Math.floor(stepCounts.length / 2)], p90: stepCounts[Math.floor(stepCounts.length * 0.9)], p99: stepCounts[Math.floor(stepCounts.length * 0.99)], max: stepCounts[stepCounts.length - 1],
  answered_within: { "5000": within(5000), "20000": within(20000), "50000": within(50000), "200000": within(200000) } };
console.log(JSON.stringify({ forms, outcomes, steps, answered_share: Number((ok / forms).toFixed(4)), needs_mpmath_first_function: needs, seconds: (Date.now() - started) / 1000 }, null, 1));
