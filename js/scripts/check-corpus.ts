// Evaluate every pure form in the library with the float64 evaluator and compare with the
// record's own test values. Usage:
//   unzip -q ../python/src/stoodfast/data/snapshot.zip -d /tmp/stoodfast-site
//   node scripts/check-corpus.ts /tmp/stoodfast-site
//   node scripts/check-corpus.ts /tmp/stoodfast-site 2000 --all-points     every test point of every form
//   ... --no-wide     double precision alone (the package before the decimal calculator)
//   ... --hosted      the hosted connector's settings: 5,000 steps, the decimal calculator only where double precision
//                     refuses or loses digits, 30 digits at most, and its work budget
//   ... --proven      also give it the proving engine, ../wasm/dist/stoodfast-arb.wasm (with --hosted: the hosted fuel allowance);
//                     the points proven are counted under answered_by: arb
//   ... --points FILE (with --all-points) also write every point double precision refused for range or precision
// Prints a JSON summary: how many forms are reproduced, and why the others are not answered.
import { readFile } from "node:fs/promises";
import { writeFileSync } from "node:fs";
import { HOSTED_WIDE, Library } from "../src/actions.ts";
import { Prover } from "../src/arb.ts";
import { parse } from "../src/evaluate.ts";
import Decimal from "../src/vendor/decimal.mjs";

const dir = process.argv[2];
if (!dir) { console.error("usage: node scripts/check-corpus.ts <unzipped snapshot directory>"); process.exit(2); }
const fetchFromDisk = (async (input: RequestInfo | URL) => {
  const path = new URL(String(input)).pathname.replace(/^\//, "");
  try { return new Response(await readFile(`${dir}/${path}`)); } catch { return new Response("", { status: 404 }); }
}) as typeof fetch;

const flag = (name: string) => process.argv.includes(name);
const hosted = flag("--hosted");
const prover = flag("--proven") ? new Prover(new WebAssembly.Module(await readFile(new URL("../../wasm/dist/stoodfast-arb.wasm", import.meta.url)))) : undefined;
if (prover) {
  prover.warmUp(parse);
  if (hosted) prover.fuel = Number(/PROVEN_FUEL = "(\d+)"/.exec(await readFile(new URL("../../worker/wrangler.toml", import.meta.url), "utf8"))![1]);
}
const lib = new Library({ fetch: fetchFromDisk, maxEntries: 5000, evalTimeLimitMs: Number(process.argv[3] ?? 2000), wide: !flag("--no-wide"), prover,
  ...(hosted ? { evalMaxSteps: 5000, ...HOSTED_WIDE } : {}) });
const alone = new Library({ fetch: fetchFromDisk, maxEntries: 5000, evalTimeLimitMs: Number(process.argv[3] ?? 2000), wide: false, ...(hosted ? { evalMaxSteps: 5000 } : {}) });
const pointsFile = flag("--points") ? process.argv[process.argv.indexOf("--points") + 1] : null;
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
// With --all-points: every test point of every form, not only the first. For each form: was a value returned at
// every point, and if not, why not; and does every value returned agree with the record's value to the digits shown.
if (process.argv.includes("--all-points")) {
  const reasons: Record<string, number> = {}, formsByReason: Record<string, string[]> = {}, digitsShown: Record<string, number> = {};
  const wrong: any[] = [], rescued: any[] = [], backends: Record<string, number> = {}, work: number[] = [];
  const Wide = Decimal.clone({ precision: 60, minE: -9e15, maxE: 9e15 });
  let points = 0, answered = 0, formsAll = 0, formsSome = 0, formsNone = 0, partialChecks = 0;
  for (const id of Object.keys(catalog.formulas).sort()) {
    let record: any;
    try { record = JSON.parse(await readFile(`${dir}/formulas/${id}.json`, "utf8")); } catch { continue; }
    for (const [form, part] of [["exact", "exact_definition"], ["most_exact", "most_exact_formula"]]) {
      const p = record.pure?.[part];
      if (!p?.python?.target || !p.test_values?.length) continue;
      const why = new Set<string>();
      let good = 0;
      for (const t of p.test_values) {
        points++;
        // A test point is a float64 value printed in its shortest form: it is given as that number, which is what the
        // record's value belongs to (a longer text, or one no float64 can hold, is given as the decimal written).
        const at: Record<string, unknown> = {};
        for (const [k, v] of Object.entries<string>(t.at)) {
          const text = String(v), x = Number(text);
          const significant = text.split(/[eE]/)[0].replace(/[+\-.]/g, "").replace(/^0+/, "").length;
          at[k] = significant <= 17 && Number.isFinite(x) && (x !== 0 ? Math.abs(x) >= 2.2250738585072014e-308 : !/[1-9]/.test(text.split(/[eE]/)[0])) ? x : text;
        }
        const r: any = await lib.run("evaluate_formula", { id, form, inputs: at, digits: prover ? 30 : 15 });
        if (r.ok) {
          good++; answered++;
          digitsShown[r.data.digits] = (digitsShown[r.data.digits] ?? 0) + 1;
          if (r.data.self_check.complete === false) partialChecks++;
          backends[r.data.backend] = (backends[r.data.backend] ?? 0) + 1;
          if (r.data.backend === "decimal") {
            work.push(r.data.work_units);
            if (pointsFile) {                                        // what double precision alone says at this point
              const before: any = await alone.run("evaluate_formula", { id, form, inputs: at, digits: 15 });
              rescued.push({ id, form, inputs: at, before: before.ok ? `${before.data.digits} digits` : (before.error.details?.reason ?? before.error.code), digits: r.data.digits, work_units: r.data.work_units });
            }
          }
          // agreement to the digits shown, less one for the rounding of the last digit
          let agrees = false;
          try {
            const want = new Wide(String(t.value)), got = new Wide(String(r.data.value));
            const scale = Wide.max(want.abs(), got.abs());
            agrees = scale.isZero() || got.minus(want).abs().div(scale).lte(new Wide(10).pow(-(r.data.digits - 1)));
          } catch { agrees = false; }
          if (!agrees) wrong.push({ id, form, at: t.at, shown: r.data.value, digits: r.data.digits, backend: r.data.backend, record: String(t.value).slice(0, 40) });
        } else {
          const reason = r.error.code === "needs_mpmath" ? (r.error.details?.reason ?? (/mp\.(\w+)/.test(r.error.message) ? "a function double precision lacks here" : "self-check out of range"))
            : r.error.code === "refused" ? "does not reproduce the test values" : r.error.code;
          why.add(reason);
          reasons[reason] = (reasons[reason] ?? 0) + 1;
        }
      }
      if (good === p.test_values.length) formsAll++; else if (good) formsSome++; else formsNone++;
      for (const reason of why) (formsByReason[reason] ??= []).push(`${id}/${form}`);
    }
  }
  console.log(JSON.stringify({ mode: "every test point", forms, points, points_answered: answered, forms_answered_at_every_point: formsAll,
    forms_refused_at_some_points: formsSome, forms_refused_at_every_point: formsNone,
    refused_points_by_reason: reasons, forms_refused_somewhere_by_reason: Object.fromEntries(Object.entries(formsByReason).map(([k, v]) => [k, v.length])),
    forms_refused_for_range_or_precision: Object.fromEntries(Object.entries(formsByReason).filter(([k]) => /flow|number|precision|range/.test(k)).map(([k, v]) => [k, v])),
    answered_by: backends, decimal_work_units: work.length ? { median: work.sort((a, b) => a - b)[Math.floor(work.length / 2)], p90: work[Math.floor(work.length * 0.9)], max: work[work.length - 1] } : null,
    digits_shown: digitsShown, answers_with_a_partial_self_check: partialChecks,
    values_that_disagree_with_the_record_at_the_digits_shown: wrong.length, disagreements: wrong.slice(0, 40), seconds: (Date.now() - started) / 1000 }, null, 1));
  if (pointsFile) writeFileSync(pointsFile, JSON.stringify(rescued));
  process.exit(0);
}
const ok = (outcomes.ok ?? 0) + (outcomes.ok_reduced_digits ?? 0);
stepCounts.sort((a, b) => a - b);
const within = (budget: number) => stepCounts.filter((n) => n <= budget).length;
const steps = { median: stepCounts[Math.floor(stepCounts.length / 2)], p90: stepCounts[Math.floor(stepCounts.length * 0.9)], p99: stepCounts[Math.floor(stepCounts.length * 0.99)], max: stepCounts[stepCounts.length - 1],
  answered_within: { "5000": within(5000), "20000": within(20000), "50000": within(50000), "200000": within(200000) } };
console.log(JSON.stringify({ forms, outcomes, steps, answered_share: Number((ok / forms).toFixed(4)), needs_mpmath_first_function: needs, seconds: (Date.now() - started) / 1000 }, null, 1));
