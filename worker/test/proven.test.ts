// The hosted proving calculator: Arb compiled to WebAssembly (wasm/dist/stoodfast-arb.wasm), driven through the
// connector as it is deployed. Held against the Python package (spec/conformance.json, spec/proven-reference.json) and
// against mpmath at 60 digits. No network. Without the engine file these tests are skipped, and say how to get it.
import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import { cases, checkCase } from "../../js/test/conformance-check.ts";
import { fakeSite, ROOT, type Shape } from "../../js/test/helpers.ts";
import { HOSTED_WIDE, Library } from "../../js/src/actions.ts";
import { ArbBackend, buildArb, NotProvable, Prover } from "../../js/src/arb.ts";
import { FLOAT_FUNCTIONS, MPMATH_ONLY, parse } from "../../js/src/evaluate.ts";
import Decimal from "../../js/src/vendor/decimal.mjs";
import { createHandler, HOSTED_FUEL } from "../src/handler.ts";

const FILE = ROOT + "wasm/dist/stoodfast-arb.wasm";
const skip = existsSync(FILE) ? false : "wasm/dist/stoodfast-arb.wasm is not here: python scripts/check_wasm.py --fetch, or wasm/build.sh";
const module = skip ? undefined : new WebAssembly.Module(readFileSync(FILE));
/** The proving calculator as the Worker starts it: warmed up, then held to the hosted allowance. */
const prover = (fuel = HOSTED_FUEL) => { const p = new Prover(module!, { fuel }); p.warmUp(parse); return p; };
/** The library with the hosted connector's settings, and any records planted beside the fixture site's. */
function hosted(options: { fuel?: number; asWritten?: boolean; shape?: Shape; records?: any[] } = {}) {
  const site = fakeSite({ asWritten: options.asWritten, shape: options.shape });
  for (const r of options.records ?? []) site.overrides.set(`formulas/${r.id}.json`, JSON.stringify(r));
  return new Library({ fetch: site.fetch, evalTimeLimitMs: 2000, evalMaxSteps: 5000, ...HOSTED_WIDE, prover: prover(options.fuel) });
}
const form = (id: string, target: string, at: Record<string, string> = {}, value?: string) => ({ id, title: id, pure: { exact_definition: {
  python: { target }, symbols: Object.fromEntries((/\((.*?)\)/.exec(target)?.[1] ?? "").split(",").map((n) => [n.trim(), {}])),
  ...(value ? { test_values: [{ at, value }] } : {}) } } });
/** A reference file's numbers: digits in groups of five, the spaces dropped here. */
const reference = (): any => JSON.parse(readFileSync(ROOT + "spec/proven-reference.json", "utf8"), (key, v) => typeof v === "string" && ["mpmath", "value", "lower", "upper"].includes(key) ? v.replaceAll(" ", "") : v);
const Wide = Decimal.clone({ precision: 90, minE: -9e15, maxE: 9e15 });

if (!skip) {
  const lib = hosted(), asWritten = hosted({ asWritten: true });
  const shapes: Record<string, Library> = { "exact-inputs": hosted({ shape: "exact-inputs" }), "float-inputs": hosted({ shape: "float-inputs" }) };
  for (const c of cases) {
    if (c.needs === "no-arb" || c.computed_only || c.action !== "evaluate_formula") continue;
    test(`hosted conformance: ${c.name}`, async () => {
      const result: any = await (c.site === "exact-as-written" ? asWritten : shapes[c.site] ?? lib).run(c.action, c.args);
      let exp = c.expect_hosted ?? c.expect;
      if (!c.needs && exp.paths?.["data.certainty"] === "computed, not proven") {       // a proof is given where a computed answer would do
        const { "data.certainty": _certainty, ...paths } = exp.paths;
        exp = { ...exp, paths, contains: undefined, absent: undefined };
      }
      checkCase(result, exp);
    });
  }
}

for (const fuel of [HOSTED_FUEL, 50 * HOSTED_FUEL]) test(`every enclosure contains the mpmath value at 60 digits, and the engine and Python give the same proven digits (fuel ${fuel})`, { skip }, async () => {
  const { points } = reference();
  const lib = hosted({ fuel });
  let contained = 0, agreed = 0, onlyPython = 0, lastDigit = 0;
  const why: Record<string, number> = {};
  for (const p of points) {
    const r: any = await lib.run("evaluate_formula", { id: p.id, form: p.form, inputs: p.inputs, digits: 30, proven: true });
    const where = `${p.id}/${p.form} ${JSON.stringify(p.inputs)}`;
    if (!r.ok) {
      const reason = String(r.error.details?.not_proven_because ?? r.error.message).slice(0, 60);
      why[reason] = (why[reason] ?? 0) + 1;
      if (p.proven) onlyPython++;
      continue;
    }
    assert.equal(r.data.certainty, "proven digits", where);
    const lower = new Wide(r.data.enclosure.lower), upper = new Wide(r.data.enclosure.upper), shown = new Wide(r.data.value.startsWith("(") ? NaN : r.data.value);
    assert.ok(lower.lte(upper), where);
    if (p.mpmath && !shown.isNaN()) {
      const value = new Wide(p.mpmath), room = Wide.max(lower.abs(), upper.abs()).times("1e-50");           // mpmath's own last digits
      assert.ok(value.gte(lower.minus(room)) && value.lte(upper.plus(room)), `${where}: ${p.mpmath} is not in [${lower}, ${upper}]`);
      // the value shown is within one unit of its last digit of both ends
      const ulp = shown.isZero() ? new Wide(0) : new Wide(10).pow(shown.e - 29);
      assert.ok(shown.minus(lower).abs().lte(ulp) && shown.minus(upper).abs().lte(ulp), `${where}: ${r.data.value}`);
      // ... and is the mpmath value rounded by the rule: to 30 digits, a half to the even digit
      assert.ok(value.toSignificantDigits(30, Decimal.ROUND_HALF_EVEN).eq(shown), `${where}: ${r.data.value}, mpmath ${p.mpmath}`);
      contained++;
    }
    if (p.proven && !String(p.proven.value).startsWith("(")) {
      assert.ok(lower.lte(new Wide(p.proven.upper)) && upper.gte(new Wide(p.proven.lower)), `${where}: the enclosures do not overlap`);
      if (r.data.value !== p.proven.value) {                                    // both are right to within one unit of the last digit
        lastDigit++;
        assert.ok(shown.minus(p.proven.value).abs().lte(new Wide(10).pow(shown.e - 29)), `${where}: ${r.data.value} and ${p.proven.value}`);
      }
      agreed++;
    }
  }
  console.log(JSON.stringify({ points: points.length, contained, agreed, same_but_for_the_last_digit: lastDigit, proven_by_python_only: onlyPython, not_proven_here: why }));
  assert.ok(contained > 330 && agreed > 330 && lastDigit === 0, `${contained} ${agreed} ${lastDigit}`);
  if (fuel > HOSTED_FUEL) assert.ok(onlyPython <= 6, `${onlyPython} points that only Python proves`);          // integrals over a finite range
});

test("a proven result has the Python package's shape and wording", { skip }, async () => {
  const lib = hosted();
  const r: any = await lib.run("evaluate_formula", { id: "kepler", inputs: { a: "1.496e11", M: "1.989e30", m: "5.972e24" } });
  const d = r.data;
  assert.equal(d.value, "31554140.3767792860880356762955");
  assert.deepEqual([d.certainty, d.backend, d.digits, d.working_precision_bits], ["proven digits", "arb", 30, 147]);
  assert.match(d.engine, /^Arb ball arithmetic \(FLINT \d+\.\d+\.\d+, WebAssembly\)$/);
  assert.equal(d.certainty_note, "every step was ball arithmetic with a rigorous error bound (Arb): the true value of this form at the inputs as read lies between enclosure.lower and enclosure.upper, and the value shown is the true value rounded to the digits shown (a half to the even digit)");
  assert.deepEqual(Object.keys(d.enclosure), ["lower", "upper", "midpoint", "radius"]);
  assert.deepEqual(d.inputs_read.a, { given: "1.496e11", read_as: "exact decimal", value: "1.496e11" });
  assert.ok(d.self_check.passed === true && d.self_check.complete === true && d.self_check.points === 5 && d.self_check.against === "proven values at the record's test points");
  assert.ok(!("not_proven_because" in d) && !("steps" in d) && !("work_units" in d));
  const hundred: any = await lib.run("evaluate_formula", { id: "kepler", digits: 100, proven: true, inputs: { a: "1.496e11", M: "1.989e30", m: "5.972e24" } });
  assert.ok(hundred.ok && hundred.data.value.replace(".", "").length === 100 && hundred.data.value.startsWith(d.value.slice(0, -1)));
});

test("what cannot be proven here is computed and says why, or is refused when a proof was asked for", { skip }, async () => {
  const lib = hosted();
  const sum = { id: "bcs-gap", form: "exact", inputs: { y: "7.80420292010394e-06", T_c: "6.56" } };
  const r: any = await lib.run("evaluate_formula", { ...sum, digits: 15 });
  if (r.ok) assert.ok(r.data.certainty === "computed, not proven" && !("enclosure" in r.data) && /infinite sum/.test(r.data.not_proven_because));
  const asked: any = await lib.run("evaluate_formula", { ...sum, proven: true });
  assert.ok(!asked.ok && asked.error.code === "refused" && asked.error.details.reason === "not provable" && /infinite sum/.test(asked.error.message) && /stoodfast\[arb\]/.test(asked.error.hint));
  const integral: any = await lib.run("evaluate_formula", { id: "debye-heat-capacity", inputs: { T: 300, Theta: 400 }, proven: true });
  assert.ok(!integral.ok && /an integral/.test(integral.error.details.not_proven_because), JSON.stringify(integral));
  // a proof that does not fit the fuel: the computed answer, with the reason; and the engine is whole again afterwards
  const tight = hosted({ fuel: 300 });
  const kepler = { id: "kepler", inputs: { a: "1e308", M: "1.989e30", m: "5.972e24" } };
  const cut: any = await tight.run("evaluate_formula", kepler);
  assert.ok(cut.ok && cut.data.certainty === "computed, not proven" && cut.data.backend === "decimal" && cut.data.value === "5.45329463810407e+452" && /processor time/.test(cut.data.not_proven_because), JSON.stringify(cut.data));
  tight.prover!.fuel = HOSTED_FUEL;
  const whole: any = await tight.run("evaluate_formula", kepler);
  assert.equal(whole.data.value, "5.45329463810406558087522012382e+452");
  assert.equal(whole.data.certainty, "proven digits");
});

test("a record whose printed values contradict the form gives no value, proven or not", { skip }, async () => {
  const lib = hosted({ records: [form("wrong-record", "def f(x):\n    return mp.exp(x)", { x: "1.0" }, "2.71"), form("rounded-record", "def f(x):\n    return mp.exp(x)", { x: "1.0" }, "2.7182818")] });
  const r: any = await lib.run("evaluate_formula", { id: "wrong-record", inputs: { x: "2" } });
  assert.ok(!r.ok && r.error.code === "refused" && /disagree/.test(r.error.message) && r.error.details.self_check.passed === false);
  const near: any = await lib.run("evaluate_formula", { id: "rounded-record", inputs: { x: "2" } });
  assert.ok(near.ok && near.data.certainty === "proven digits" && near.data.self_check.record_values_agree_to_digits === 7 && near.data.warnings.some((w: string) => /about 7 digits/.test(w)), JSON.stringify(near));
});

test("hostile forms and extreme values: an answer or a refusal, inside the fuel, and the next request is served", { skip }, async () => {
  const records = [
    form("tower", "def f(x):\n    return mp.exp(mp.exp(mp.exp(mp.exp(x))))"),
    form("zero", "def f(x):\n    return x - x"), form("nought", "def f(x):\n    return x * 0"), form("pole", "def f(x):\n    return 1 / (x - 1)"),
    form("long-sum", "def f(x):\n    return mp.nsum(lambda n: mp.besselj(n, x) * mp.zeta(n + 2), [1, 1000000])"),
    form("huge-bessel", "def f(x):\n    return mp.besselj(x, 1000000 * x)"), form("huge-gamma", "def f(x):\n    return mp.gamma(x) / mp.zeta(x)"),
    form("huge-polylog", "def f(x):\n    return mp.polylog(x, mp.mpf(-1) / 3)"), form("huge-hyp", "def f(x):\n    return mp.hyp2f1(x, x, 1 / x, mp.mpf(1) / 2)"),
    form("no-root", "def f(x):\n    return mp.findroot(lambda t: t*t + x, 1)"), form("double-root", "def f(x):\n    return mp.findroot(lambda t: (t - x)**2, 1)"),
    form("kinked-root", "def f(x):\n    return mp.findroot(lambda t: mp.fabs(t) - x, 1)"),
    form("deep", "def f(x):\n    return " + "mp.exp(-".repeat(90) + "x" + ")".repeat(90)), form("deeper", "def f(x):\n    return " + "(".repeat(5000) + "x" + ")".repeat(5000)),
    form("wide", "def f(x):\n    return " + Array.from({ length: 12000 }, (_, i) => `mp.sin(x*${i})`).join(" + ")),
    form("sums-in-sums", "def f(x):\n    return mp.nsum(lambda a: mp.nsum(lambda b: mp.nsum(lambda c: x*a*b*c, [1, 2000]), [1, 2000]), [1, 2000])"),
    form("code", "def f(x):\n    return __import__('os').system('id')"), form("arity", "def f(x):\n    return mp.sin(x, x, x)"),
    form("function-as-value", "def f(x):\n    return mp.nsum(x, [1, 3])"), form("infinite", "def f(x):\n    return x + mp.inf"),
  ];
  const lib = hosted({ records });
  const run = async (id: string, x: unknown, more: object = {}): Promise<any> => lib.run("evaluate_formula", { id, inputs: { x }, ...more });
  for (const r of records) {
    for (const x of ["1", "1e99999", "-1e-99999", 1e308, "0", "2.5"]) {
      for (const digits of [6, 100]) {
        const spentBefore = performance.now();
        const got = await run(r.id, x, { digits });
        assert.ok(performance.now() - spentBefore < 4000, `${r.id} at ${x}: took too long`);
        assert.ok(got.ok ? ["proven digits", "computed, not proven"].includes(got.data.certainty) : typeof got.error.code === "string", r.id);
        assert.ok(got.ok || got.error.code !== "unavailable", `${r.id} at ${x}: ${JSON.stringify(got.error)}`);
      }
    }
    // the engine serves the next request whatever the last one did to it
    const next: any = await lib.run("evaluate_formula", { id: "hall-factor", inputs: { S: "0.0001" }, proven: true, digits: 20 });
    assert.equal(next.data?.value, "1.0664258606640422420", `after ${r.id}: ${JSON.stringify(next.error)}`);
  }
  const zero = await run("nought", "0.1", { proven: true });
  assert.ok(zero.ok && zero.data.value === "0" && zero.data.certainty === "proven digits");
  for (const [id, x] of [["zero", "0.1"], ["pole", "1"], ["no-root", "1"], ["double-root", "2"], ["kinked-root", "0"], ["infinite", "1"], ["long-sum", "1"], ["function-as-value", "1"]]) {
    const r = await run(id, x, { proven: true });
    assert.ok(!r.ok && r.error.code === "refused", `${id}: ${JSON.stringify(r)}`);
  }
  assert.equal((await run("tower", "0", { proven: true, digits: 20 })).data.value, "3814279.1047602205922");
  const far: any = await lib.run("evaluate_formula", { id: "kepler", inputs: { a: "1e-99999", M: "1e99999", m: "1" }, digits: 100, proven: true });
  assert.ok(far.ok && far.data.value.endsWith("e-199993"));
  for (const bad of ["__import__('os')", "1e", "0x10", "inf", "nan", "1e999999", "９", "9".repeat(401)]) {
    const h: any = await lib.run("evaluate_formula", { id: "kepler", inputs: { a: bad, M: "1", m: "1" } });
    assert.ok(!h.ok && h.error.code === "invalid_input", bad);
  }
});

test("many requests: the engine's memory does not grow, and answers do not change", { skip }, async () => {
  const lib = hosted();
  const ask = () => lib.run("evaluate_formula", { id: "bcs-critical-field", form: "most_exact", inputs: { T: "6.55994615303100384938864649416", T_c: "6.56", H_c0: "21544.346900318822" } }) as Promise<any>;
  const first = (await ask()).data.value;
  const size = () => lib.prover!.engine.open(0).memory.buffer.byteLength;
  for (let i = 0; i < 50; i++) await ask();
  const settled = size();
  for (let i = 0; i < 400; i++) assert.equal((await ask()).data.value, first);
  assert.equal(size(), settled);
  assert.equal(lib.prover!.engine.starts, 1);
});

test("the engine's functions: every one a form may use, against mpmath, and none runs without its counterpart", { skip }, async () => {
  const { functions } = reference();
  const p = prover(2_000_000_000);
  const tested = new Set<string>();
  for (const { expression, value } of functions) {
    const parsed = parse(`def f(x):\n    return ${expression}\n`);
    const [got, lower, upper] = p.session((s) => {
      const [be, r] = s.prove((b) => ({ value: buildArb(parsed, b)({ x: b.int(1) }) }), 40);
      const e = be.enclosure(r.value);
      return [be.toText(r.value), new Wide(e.lower), new Wide(e.upper)] as const;
    });
    const want = new Wide(value), room = want.abs().times("1e-57");
    assert.ok(want.gte(lower.minus(room)) && want.lte(upper.plus(room)), `${expression}: ${got}, mpmath ${value}`);
    for (const n of parsed.mpNames) tested.add(n);
  }
  const x = p.engine.open(1e6), be = new ArbBackend(x, 30, 150), missing: string[] = [];
  for (const name of [...FLOAT_FUNCTIONS, ...MPMATH_ONLY]) {
    let has = true;
    try { be.function(name); } catch (e) { assert.ok(e instanceof NotProvable); has = false; }
    if (has && !tested.has(name) && name !== "quad") missing.push(name);
  }
  assert.deepEqual(missing, [], "functions with no reference value");
});

test("the connector with the engine: proofs over HTTP, the switch that turns them off, and what /health says", { skip }, async () => {
  const site = fakeSite();
  const on = createHandler({ fetch: site.fetch, prover: prover() }), off = createHandler({ fetch: site.fetch });
  const ask = async (handle: (r: Request) => Promise<Response>, path: string): Promise<any> => { const r = await handle(new Request("https://mcp.example.test" + path)); return { status: r.status, body: await r.json() }; };
  const path = "/v1/evaluate_formula?id=kepler&inputs.a=1e308&inputs.M=1.989e30&inputs.m=5.972e24";
  const proven = await ask(on, path + "&proven=true");
  assert.equal(proven.status, 200);
  assert.equal(proven.body.data.value, "5.45329463810406558087522012382e+452");
  const computed = await ask(off, path);
  assert.deepEqual([computed.body.data.value, computed.body.data.backend, "not_proven_because" in computed.body.data], ["5.45329463810407e+452", "decimal", false]);
  assert.equal((await ask(off, path + "&proven=true")).body.error.details.reason, "no ball arithmetic here");
  assert.deepEqual((await ask(on, "/health")).body.calculators, { proven: "on", decimal: "on", double: "on" });
  assert.deepEqual((await ask(off, "/health")).body.calculators, { proven: "off", decimal: "on", double: "on" });
  assert.match((await ask(on, "/health")).body.proven_engine, /FLINT/);
});

test("no .wasm file is in the npm packages' lists of files, and the JavaScript package loads none", () => {
  for (const name of ["js", "mcp-npx"]) {
    const files: string[] = JSON.parse(readFileSync(`${ROOT}${name}/package.json`, "utf8")).files;
    assert.ok(files.every((f) => ["dist", "README.md", "LICENSE", "NOTICE"].includes(f)), name);
    const walk = (dir: string): string[] => existsSync(dir) ? readdirSync(dir, { withFileTypes: true }).flatMap((e) => e.isDirectory() && e.name !== "node_modules" ? walk(`${dir}/${e.name}`) : [`${dir}/${e.name}`]) : [];
    assert.deepEqual([...walk(`${ROOT}${name}/src`), ...walk(`${ROOT}${name}/dist`)].filter((f) => f.endsWith(".wasm")), []);
  }
});

test("a refusal after a proof that could not be had says why there was no proof", { skip }, async () => {
  const r: any = await hosted().run("evaluate_formula", { id: "debye-heat-capacity", inputs: { T: 300, Theta: 400 } });
  assert.ok(!r.ok && r.error.code === "timeout" && /an integral/.test(r.error.details.not_proven_because), JSON.stringify(r));
});

// ---- test values of version 2: exact decimal inputs, each value with the digits known and how ----
const E_01 = "1.10517091807564762481170782649";                        // exp(0.1), 0.1 being one tenth
const PROVEN_ROW = { at: { x: "0.1" }, value: E_01, digits: 30, certainty: "proven", lower: "1.105170918075647624811707826490246668", upper: "1.105170918075647624811707826490246669" };
const exactRecord = (id: string, row: any, version: number | undefined = 2) => ({ id, title: id, pure: { exact_definition: { python: { target: "def f(x):\n    return mp.exp(x)" }, symbols: { x: {} },
  test_values: [row], ...(version ? { test_values_version: version } : {}) } } });

test("exact inputs are read as decimals, and the record's enclosure must meet the engine's", { skip }, async () => {
  const records = [exactRecord("meets", PROVEN_ROW), { ...exactRecord("no-version", PROVEN_ROW, 0) },
    exactRecord("gap", { ...PROVEN_ROW, lower: "1.10517091807564762481170783", upper: "1.10517091807564762481170784" }),
    exactRecord("float-value", { ...PROVEN_ROW, value: "1.10517091807564763094663882346", lower: "1.105170918075647630946638823460", upper: "1.105170918075647630946638823461" }),
    { ...exactRecord("old-shape", { at: { x: "0.1" }, value: "1.10517091807564763094663882346" }, 0) },
    exactRecord("eight-digits", { at: { x: "0.1" }, value: "1.1051709", digits: 8, certainty: "computed" })];
  const lib = hosted({ records });
  const run = (id: string): Promise<any> => lib.run("evaluate_formula", { id, inputs: { x: "2" }, proven: true }) as Promise<any>;
  for (const id of ["meets", "no-version"]) {
    const r = await run(id);
    assert.ok(r.ok && /they meet/.test(r.data.self_check.compared) && r.data.self_check.max_relative_difference < 1e-29 && !r.data.warnings.length, JSON.stringify(r));
  }
  for (const id of ["gap", "float-value"]) {
    const r = await run(id);
    assert.ok(!r.ok && r.error.code === "refused" && /disagree/.test(r.error.message), `${id}: ${JSON.stringify(r)}`);
  }
  const old = await run("old-shape");
  assert.ok(old.ok && old.data.self_check.tolerance === 1e-6 && old.data.self_check.max_relative_difference < 1e-28, JSON.stringify(old));
  const short = await run("eight-digits");
  assert.ok(short.ok && short.data.self_check.passed === true && !("record_values_agree_to_digits" in short.data.self_check), JSON.stringify(short));
});

test("proven values follow the rounding rule: a half to the even digit, and the result says when it was half way", { skip }, async () => {
  const lib = hosted({ records: [form("itself", "def f(x):\n    return x * 3 / 3")] });
  for (const [x, digits, want] of [["1.0000025", 7, "1.000002"], ["1.0000035", 7, "1.000004"], ["-1.0000025", 7, "-1.000002"], ["9.9999995", 7, "10.00000"],
    ["1.00000250000000000000000000000000001", 7, "1.000003"], ["1.00000249999999999999999999999999999", 7, "1.000002"]] as const) {
    const r: any = await lib.run("evaluate_formula", { id: "itself", inputs: { x }, digits, proven: true });
    assert.ok(r.ok && r.data.value === want && /half way point/.test(r.data.certainty_note) === x.length < 25, JSON.stringify(r));
  }
});

test("running out of the allowance in a self-check leaves the proof standing, wherever it happens", { skip }, async () => {
  // a far test point of this record is cut off at its share of the allowance: at any of these allowances that may fall
  // inside a step of the library or while a result is read, and the value, proven and checked once, stays proven
  const inputs = { r: 0.062, r_m: 0.058, s: 1e-13, w: 100, D: 1e-12, t: 60 };
  for (let fuel = 100_000; fuel <= 300_000; fuel += 1_000) {
    const r: any = await hostedAt(fuel).run("evaluate_formula", { id: "faxen-lamm-sedimentation-boundary", inputs, digits: 15 });
    assert.ok(r.ok && r.data.certainty === "proven digits" && r.data.self_check.points >= 1, `fuel ${fuel}: ${r.data?.not_proven_because ?? JSON.stringify(r.error)}`);
  }
});
let shared: Library | undefined;
function hostedAt(fuel: number): Library {
  shared ??= hosted({ shape: "float-inputs" });
  shared.prover!.fuel = fuel;
  return shared;
}
