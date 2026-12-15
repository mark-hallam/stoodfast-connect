// The whitelist evaluator: what it accepts, its numerics, and hostile input it must refuse.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { build, constantValue, Deadline, erf, erfc, findroot, gamma, judge, lambertw, loggamma, meaningfulDigits, MIN_NORMAL, nsum, parse, quad, RangeGuard, readNumber } from "../src/evaluate.ts";
import { StoodfastError } from "../src/spec.ts";
import { Library } from "../src/actions.ts";
import { fakeSite, fixtureLibrary, fixtureRecord, ROOT } from "./helpers.ts";

const GOOD = "def f(x, y):\n    return (mp.mpf(3)/4 * mp.power(x, mp.mpf(2)) + mp.exp(-y) * mp.pi)\n";
const close = (a: number, b: number, rel = 1e-12) => assert.ok(Math.abs(a - b) <= rel * Math.max(Math.abs(a), Math.abs(b), 1e-300), `${a} vs ${b}`);
const code = (fn: () => unknown): string => {
  try { fn(); } catch (e) { return e instanceof StoodfastError ? e.code : "threw " + String(e); }
  return "no error";
};

const HOSTILE: Record<string, unknown> = {
  "import statement": "def f(x):\n    import os\n    return x\n",
  "__import__ call": "def f(x):\n    return __import__('os').system('id')\n",
  "require": "def f(x):\n    return require('child_process')\n",
  "process": "def f(x):\n    return process.env\n",
  "globalThis": "def f(x):\n    return globalThis\n",
  "constructor chain": "def f(x):\n    return x.constructor.constructor('return process')()\n",
  "prototype": "def f(x):\n    return x.__proto__\n",
  "eval": "def f(x):\n    return eval('1+1')\n",
  "fetch": "def f(x):\n    return fetch('https://evil.example')\n",
  "attribute on argument": "def f(x):\n    return x.__class__\n",
  "dunder attribute on mp": "def f(x):\n    return mp.__class__\n",
  "attribute of a function": "def f(x):\n    return mp.exp.__globals__\n",
  "function not on the whitelist": "def f(x):\n    return mp.workdps(10)\n",
  "bare function reference": "def f(x):\n    return mp.exp\n",
  "subscript": "def f(x):\n    return x[0]\n",
  "string constant": "def f(x):\n    return 'rm -rf /'\n",
  "template string": "def f(x):\n    return `x`\n",
  "complex constant": "def f(x):\n    return 1j\n",
  "hex constant": "def f(x):\n    return 0x10\n",
  "boolean constant": "def f(x):\n    return True\n",
  "comprehension": "def f(x):\n    return [i for i in x]\n",
  "conditional expression": "def f(x):\n    return 1 if x else 2\n",
  "comparison": "def f(x):\n    return x < 1\n",
  "boolean operator": "def f(x):\n    return x and 1\n",
  "walrus": "def f(x):\n    return (y := x)\n",
  "keyword argument": "def f(x):\n    return mp.quad(lambda t: t, [0, 1], maxdegree=99)\n",
  "starred argument": "def f(x):\n    return mp.exp(*x)\n",
  "default argument": "def f(x=1):\n    return x\n",
  "varargs": "def f(*x):\n    return 1\n",
  "decorator": "@mp.exp\ndef f(x):\n    return x\n",
  "annotation": "def f(x: int):\n    return x\n",
  "return annotation": "def f(x) -> int:\n    return x\n",
  "two statements": "def f(x):\n    y = x\n    return y\n",
  "statement after the function": "def f(x):\n    return x\nimport os\n",
  "second expression": "def f(x):\n    return x; mp.exp(1)\n",
  "two functions": "def f(x):\n    return x\ndef g(x):\n    return x\n",
  "bare expression": "__import__('os').system('id')\n",
  "global name": "def f(x):\n    return y\n",
  "shadowing mp": "def f(mp):\n    return mp.exp(1)\n",
  "dunder parameter": "def f(__proto__):\n    return __proto__\n",
  "keyword as parameter": "def f(lambda):\n    return 1\n",
  "repeated parameter": "def f(x, x):\n    return x\n",
  "lambda outside a higher-order call": "def f(x):\n    return (lambda: x)\n",
  "lambda as a later argument": "def f(x):\n    return mp.quad(mp.exp(1), lambda t: t)\n",
  "lambda in a plain function": "def f(x):\n    return mp.exp(lambda t: t)\n",
  "lambda shadowing mp": "def f(x):\n    return mp.quad(lambda mp: mp.exp(1), [0, 1])\n",
  "call of a call": "def f(x):\n    return mp.exp(x)(1)\n",
  "call of an argument": "def f(x):\n    return x(1)\n",
  "floor division": "def f(x):\n    return x // 2\n",
  "modulo": "def f(x):\n    return x % 2\n",
  "shift": "def f(x):\n    return 1 << 100\n",
  "bitwise not": "def f(x):\n    return ~x\n",
  "set literal": "def f(x):\n    return {x}\n",
  "nested list": "def f(x):\n    return mp.quad(lambda t: t, [[0, 1]])\n",
  "bare list": "def f(x):\n    return [x]\n",
  "huge number literal": "def f(x):\n    return " + "9".repeat(5000) + "\n",
  "infinite float literal": "def f(x):\n    return 1e999\n",
  "comment": "def f(x):\n    return x # hi\n",
  "unicode name": "def f(x):\n    return ｘ\n",
  "syntax error": "def f(x):\n    return (\n",
  "nul byte": "def f(x):\n    return x\u0000\n",
  "empty": "",
  "not text": 12345,
  "null": null,
  "object": { toString: () => "def f(x):\n    return x\n" },
};

test("accepts the library's form and evaluates it", () => {
  const parsed = parse(GOOD);
  assert.deepEqual(parsed.args, ["x", "y"]);
  assert.deepEqual([...parsed.mpNames].sort(), ["exp", "mpf", "pi", "power"]);
  close(build(parsed, new Deadline(1000))({ x: 2, y: 0 }), 3 + Math.PI);
});

test("operator precedence matches Python", () => {
  const ev = (expr: string, env: Record<string, number> = {}) =>
    build(parse(`def f(${Object.keys(env).join(", ")}):\n    return ${expr}\n`), new Deadline(1000))(env);
  assert.equal(ev("-2**2"), -4);
  assert.equal(ev("2**-1"), 0.5);
  assert.equal(ev("2**3**2"), 512);
  assert.equal(ev("1 - 2 - 3"), -4);
  assert.equal(ev("8 / 4 / 2"), 1);
  assert.equal(ev("2 + 3 * 4"), 14);
  assert.equal(ev("-(x + 1) * 2", { x: 3 }), -8);
  assert.equal(ev("+x", { x: 3 }), 3);
  assert.equal(ev("1.5e2 + .5"), 150.5);
});

for (const [name, source] of Object.entries(HOSTILE)) {
  test(`refuses: ${name}`, () => {
    assert.equal(code(() => parse(source)), "refused");
  });
}

test("oversized and deeply nested forms are refused, not crashed on", () => {
  assert.equal(code(() => parse("def f(x):\n    return " + "x + ".repeat(60_000) + "x\n")), "refused");
  assert.equal(code(() => parse("def f(x):\n    return " + "(".repeat(5000) + "x" + ")".repeat(5000) + "\n")), "refused");
  assert.equal(code(() => parse("def f(x):\n    return " + Array(25_000).fill("mp.exp(x)").join(" + ") + "\n")), "refused");
  assert.equal(code(() => parse("def f(x):\n    return " + "-".repeat(50_000) + "x\n")), "refused");
});

test("the package source never evaluates text as code", () => {
  for (const file of ["evaluate.ts", "actions.ts", "store.ts", "search.ts", "accuracy.ts", "cite.ts", "mcp.ts", "spec.ts", "index.ts"]) {
    const source = readFileSync(`${ROOT}js/src/${file}`, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/\/\/.*$/gm, "");
    assert.ok(!/\beval\s*\(/.test(source), `${file} calls eval`);
    assert.ok(!/new\s+Function\b|\bFunction\s*\(/.test(source), `${file} builds a Function`);
    assert.ok(!/\bimport\s*\(/.test(source), `${file} uses dynamic import`);
    assert.ok(!/child_process|node:vm|\bvm\.|setTimeout\s*\(\s*["'`]/.test(source), `${file} reaches for a code runner`);
  }
});

test("special functions agree with reference values", () => {
  close(gamma(5), 24);
  close(gamma(0.5), Math.sqrt(Math.PI), 1e-14);
  close(gamma(-1.5), 2.3632718012073547, 1e-13);
  close(loggamma(100), 359.1342053695754, 1e-14);
  close(erf(0.5), 0.5204998778130465, 1e-14);
  close(erf(3), 0.9999779095030014, 1e-14);
  close(erfc(3), 2.209049699858544e-05, 1e-13);
  close(erfc(10), 2.088487583762545e-45, 1e-12);
  close(erfc(-1), 1.8427007929497148, 1e-14);
  close(lambertw(1), 0.5671432904097838, 1e-14);
  close(lambertw(-0.3), -0.4894022271802149, 1e-12);
  close(lambertw(1e10), 20.02868541330495, 1e-13);
  assert.equal(lambertw(0), 0);
});

test("quadrature, root finding and summation agree with reference values", () => {
  const d = () => new Deadline(2000);
  close(quad((x) => x * x, [0, 3], d()), 9, 1e-13);
  close(quad((x) => Math.exp(-x * x), [-Infinity, Infinity], d()), Math.sqrt(Math.PI), 1e-12);
  close(quad((x) => Math.exp(-x), [0, Infinity], d()), 1, 1e-12);
  close(quad((x) => 1 / Math.sqrt(x), [0, 1], d()), 2, 1e-9);                    // end-point singularity
  close(quad((x) => x ** 3 / (Math.exp(x) - 1), [0, Infinity], d()), Math.PI ** 4 / 15, 1e-11);
  close(quad((x) => Math.sin(x), [0, Math.PI, 2 * Math.PI], d()), 0, 1) ;
  close(findroot((x) => x * x - 2, 1, d()), Math.SQRT2, 1e-14);
  close(findroot((x) => Math.cos(x) - x, 0.5, d()), 0.7390851332151607, 1e-14);
  close(nsum((n) => 1 / (n * n * n * n), [1, Infinity], d()), Math.PI ** 4 / 90, 1e-9);
  close(nsum((n) => 0.5 ** n, [0, Infinity], d()), 2, 1e-14);
  close(nsum((n) => n, [1, 100], d()), 5050);
  assert.equal(code(() => nsum((n) => 1 / n, [1, Infinity], new Deadline(50))), "timeout");
});

test("a runaway evaluation is stopped", () => {
  const src = "def f(x):\n    return mp.quad(lambda a: mp.quad(lambda b: mp.quad(lambda c: mp.quad(lambda d: mp.sin(a * b * c * d + x), [0, 50]), [0, 50]), [0, 50]), [0, 50])\n";
  const fn = build(parse(src), new Deadline(100));
  assert.equal(code(() => fn({ x: 1 })), "timeout");
});

test("functions that need arbitrary precision are named, not guessed", () => {
  for (const fn of ["polylog(2, x)", "besselj(0, x)", "zeta(x)"]) {
    const parsed = parse(`def f(x):\n    return mp.${fn}\n`);
    assert.equal(code(() => build(parsed, new Deadline(100))), "needs_mpmath");
  }
});

test("inputs that are not plain numbers are refused", () => {
  for (const bad of ["__import__('os')", "1; import os", "0x10", "1e", "--1", "NaN", "Infinity", "1_000", "１２", "", " ", "1+1", "mp.pi",
    "1e999", [1], { a: 1 }, null, true, NaN, Infinity, undefined, "9".repeat(401)]) {
    assert.equal(code(() => readNumber("x", bad)), "invalid_input", String(bad).slice(0, 30));
  }
  assert.equal(readNumber("x", " 1.5e-3 "), 0.0015);
  assert.equal(readNumber("x", 3), 3);
});

test("constant definitions are arithmetic only", () => {
  close(constantValue("h/(2*pi)", { h: 6.62607015e-34 }), 6.62607015e-34 / (2 * Math.PI));
  close(constantValue("2*pi^5*k_B^4/(15*h^3*c^2)", { k_B: 1.380649e-23, h: 6.62607015e-34, c: 299792458 }), 5.670374419184431e-8, 1e-12);
  assert.equal(constantValue("6.02214076e23", {}), 6.02214076e23);
  for (const bad of ["__import__('os')", "h.constructor", "fetch('x')", "h if h else 1", "[h]", "unknown_name", "lambda: 1", "h; h", "`h`"]) {
    assert.equal(code(() => constantValue(bad, { h: 1 })), "refused", bad);
  }
});

test("a record whose Python form tries to import os is refused, and so is the rest of that record", async () => {
  const { lib, site } = fixtureLibrary({ wide: false });
  const evil = await fixtureRecord("kepler");
  evil.pure.exact_definition.python.target = "def f(G, M, a, m):\n    import os\n    os.system('touch /tmp/stoodfast-js-pwned')\n    return a\n";
  site.overrides.set("formulas/kepler.json", JSON.stringify(evil));
  let r: any = await lib.run("evaluate_formula", { id: "kepler", inputs: { a: 1, M: 1, m: 1 } });
  assert.equal(r.ok, false);
  assert.equal(r.error.code, "refused");
  assert.match(r.error.message, /pure form refused/);

  const { lib: lib2, site: site2 } = fixtureLibrary({ wide: false });
  const sneaky = await fixtureRecord("kepler");
  sneaky.pure.most_exact_formula = { ...sneaky.pure.exact_definition, python: { target: "def f(a):\n    return globalThis.process.exit(1)\n" } };
  site2.overrides.set("formulas/kepler.json", JSON.stringify(sneaky));
  r = await lib2.run("evaluate_formula", { id: "kepler", inputs: { a: 1, M: 1, m: 1 } });
  assert.equal(r.error.code, "refused");                          // one hostile form taints the whole record
});

test("a record that lies about its test values gets no number", async () => {
  const { lib, site } = fixtureLibrary({ wide: false });
  const wrong = await fixtureRecord("kepler");
  wrong.pure.exact_definition.python.target = "def f(G, M, a, m):\n    return (a * M * m * G)\n";
  site.overrides.set("formulas/kepler.json", JSON.stringify(wrong));
  const r: any = await lib.run("evaluate_formula", { id: "kepler", inputs: { a: 1, M: 1, m: 1 } });
  assert.equal(r.error.code, "refused");
  assert.match(r.error.message, /did not reproduce the test values/);
});

test("forms that need mpmath say so; heavy forms never return an unchecked number", async () => {
  const { lib } = fixtureLibrary({ wide: false });
  let r: any = await lib.run("evaluate_formula", { id: "hall-factor", inputs: { eta: 5 } });     // polylog
  assert.equal(r.error.code, "needs_mpmath");
  assert.match(r.error.hint, /pip install/);
  r = await lib.run("evaluate_formula", { id: "colebrook-friction-factor", inputs: { Re: 1e5, r: 1e-4 }, digits: 12 });    // findroot
  assert.equal(r.ok, true, JSON.stringify(r.error));
  assert.ok(Math.abs(r.data.value_float - 0.018513866077471644) < 1e-12);
  assert.equal(r.data.self_check.passed, true);
  r = await lib.run("evaluate_formula", { id: "debye-heat-capacity", inputs: { T: 2, Theta: 100 }, digits: 12 });         // quad, derived constant R
  assert.equal(r.ok, true, JSON.stringify(r.error));
  assert.ok(Math.abs(r.data.value_float / 0.0155501615245535838653398239676 - 1) < 1e-9);
  assert.equal(r.data.constants.R, "N_A*k_B");
});

test("limits on inputs", async () => {
  const { lib } = fixtureLibrary({ wide: false });
  const many = Object.fromEntries(Array.from({ length: 65 }, (_, i) => [`x${i}`, 1]));
  for (const args of [{ id: "kepler", inputs: many }, { id: "kepler", inputs: { "a b": 1 } }, { id: "kepler", inputs: "a=1" },
    { id: "kepler", inputs: { a: 1, M: 1, m: 1 }, digits: 100000 }, { id: "kepler", inputs: { a: [1], M: 1, m: 1 } }]) {
    const r: any = await lib.run("evaluate_formula", args);
    assert.equal(r.error?.code, "invalid_input", JSON.stringify(args).slice(0, 80));
  }
  const r: any = await lib.run("search_formulas", { query: "x".repeat(301) });
  assert.equal(r.error.code, "invalid_input");
});

test("a value is returned only when every chosen test point was checked", async () => {
  // Whatever the time limit, the outcome is a fully checked value or a refusal: never a number
  // 'verified' by the one or two test points that were reached before time ran out.
  for (const ms of [0, 1, 2, 3, 5, 10, 50, 2000]) {
    const lib = new Library({ fetch: fakeSite().fetch, evalTimeLimitMs: ms });
    const r: any = await lib.run("evaluate_formula", { id: "debye-heat-capacity", inputs: { T: 2, Theta: 100 }, digits: 12 });
    if (r.ok) assert.equal(r.data.self_check.points, 5, `limit ${ms} ms`);
    else assert.equal(r.error.code, "timeout", `limit ${ms} ms: ${JSON.stringify(r.error)}`);
  }
});

test("a step budget stops a long calculation with a clear message (the brake on hosts where the clock stands still)", async () => {
  const lib = new Library({ fetch: fakeSite().fetch, evalMaxSteps: 5000 });
  const heavy: any = await lib.run("evaluate_formula", { id: "debye-heat-capacity", inputs: { T: 2, Theta: 100 } });
  assert.equal(heavy.error.code, "timeout");
  assert.match(heavy.error.message, /needs more computing than this server allows/);
  assert.match(heavy.error.hint, /pip install/);
  const light: any = await lib.run("evaluate_formula", { id: "hall-factor", inputs: { S: 1e-4 } });
  assert.equal(light.ok, true);
  assert.ok(light.data.steps > 0 && light.data.steps <= 5000);
  const d = new Deadline(60_000, 10);
  assert.throws(() => { for (let i = 0; i < 11; i++) d.check(); }, /more computing/);
  assert.equal(d.expired(), true);
});

/** A record whose form is (1 + x) - 1: exact for ordinary x, and all cancellation for a tiny one. */
async function cancellingRecord(): Promise<any> {
  const rec = JSON.parse(JSON.stringify(await fixtureRecord("kepler")));
  rec.id = "one-plus-x-minus-one";
  const pure = rec.pure.exact_definition;
  pure.python = { target: "def f(x):\n    return ((mp.mpf(1) + x) + mp.mpf(-1))\n" };
  pure.symbols = { x: { unit: "1", meaning: "a number" } };
  pure.constants = [];
  pure.test_values = [0.5, 1, 2, 4, 8].map((v) => ({ at: { x: String(v) }, value: String(v) }));
  rec.pure = { exact_definition: pure };
  return rec;
}

test("double precision never returns a number it cannot hold or cannot tell from zero", async () => {
  const guard = new RangeGuard();
  const run = (source: string, values: Record<string, number>) => { guard.reset(); return build(parse(source), new Deadline(5000), guard)(values); };
  // underflow: zero (or a value below full precision) from non-zero terms is not a result
  for (const [source, values] of [["def f(x):\n    return mp.exp(x)\n", { x: -1000 }], ["def f(x):\n    return x * x\n", { x: 1e-200 }],
    ["def f(x):\n    return mp.power(mp.exp(x), mp.mpf(-1))\n", { x: 1000 }], ["def f(x):\n    return mp.erfc(x)\n", { x: 40 }],
    ["def f(x):\n    return x / mp.exp(mp.mpf(700))\n", { x: 1e-10 }]] as const) {
    assert.equal(judge(run(source, values), guard).why, "underflow", source);
  }
  assert.equal(judge(run("def f(x):\n    return x * x * x\n", { x: 1e308 }), guard).why, "overflow");
  assert.equal(judge(run("def f(x):\n    return mp.exp(x) * mp.exp(mp.mpf(-1) * x)\n", { x: 1000 }), guard).why, "undefined");
  // an honest zero is still a zero: a zero input, the logarithm of one, a whole-number difference
  for (const [source, values] of [["def f(x):\n    return x * mp.exp(mp.mpf(2))\n", { x: 0 }], ["def f(x):\n    return mp.log(x)\n", { x: 1 }],
    ["def f(x):\n    return x + mp.mpf(-3)\n", { x: 3 }]] as const) {
    const value = run(source, values);
    assert.ok(value === 0 && judge(value, guard).ok, source);
  }
  assert.equal(MIN_NORMAL, 2.2250738585072014e-308);
  assert.equal(meaningfulDigits(1, [1, 1, 1]), 15);
  assert.equal(meaningfulDigits(1, [null, null, null]), 0);
  assert.equal(meaningfulDigits(0, [1e-20, 0, 0]), 0);
  assert.equal(meaningfulDigits(1, [1 + 1e-9, 1, null]), 9);

  const { lib, site } = fixtureLibrary({ wide: false });
  site.overrides.set("formulas/one-plus-x-minus-one.json", JSON.stringify(await cancellingRecord()));
  const fine: any = await lib.run("evaluate_formula", { id: "one-plus-x-minus-one", inputs: { x: "0.75" } });
  assert.ok(fine.ok && fine.data.value === "0.750000000000000" && fine.data.digits === 15 && fine.data.self_check.complete === true);
  const some: any = await lib.run("evaluate_formula", { id: "one-plus-x-minus-one", inputs: { x: "1.1e-7" } });
  assert.ok(some.ok && some.data.digits >= 6 && some.data.digits <= 10 && some.data.warnings.some((w: string) => w.includes("digits are meaningful")));
  assert.ok(Math.abs(Number(some.data.value) / 1.1e-7 - 1) < 10 ** -(some.data.digits - 1));        // the digits shown are right
  for (const x of ["1.1e-12", "1e-17"]) {                           // too few digits left, or nothing left at all
    const lost: any = await lib.run("evaluate_formula", { id: "one-plus-x-minus-one", inputs: { x } });
    assert.ok(!lost.ok && lost.error.code === "needs_mpmath" && lost.error.details.reason === "loss of precision", JSON.stringify(lost.error));
    assert.match(lost.error.message, /no value is returned/);
    assert.match(lost.error.hint, /mpmath/);
  }
});

test("a test value outside double range is not a passed check", async () => {
  const rec = await cancellingRecord();
  rec.id = "tiny-values";
  const pure = rec.pure.exact_definition;
  pure.python = { target: "def f(x):\n    return mp.exp(x)\n" };
  const tiny = { at: { x: "-1000000.0" }, value: "3.29683147808856236604778740137e-434295" };
  pure.test_values = [tiny, tiny, tiny, tiny, { at: { x: "0.0" }, value: "1.0" }];
  const { lib, site } = fixtureLibrary({ wide: false });
  site.overrides.set("formulas/tiny-values.json", JSON.stringify(rec));
  const ok: any = await lib.run("evaluate_formula", { id: "tiny-values", inputs: { x: "1" } });
  assert.equal(ok.ok, true);
  assert.deepEqual([ok.data.self_check.passed, ok.data.self_check.points, ok.data.self_check.complete, ok.data.self_check.outside_range], [true, 1, false, 4]);
  assert.ok(ok.data.warnings.some((w: string) => w.includes("self-check is partial")));
  const under: any = await lib.run("evaluate_formula", { id: "tiny-values", inputs: { x: "-1000000" } });
  assert.ok(!under.ok && under.error.details.reason === "underflow" && !JSON.stringify(under).includes('"value"'));
  const over: any = await lib.run("evaluate_formula", { id: "tiny-values", inputs: { x: "1000" } });
  assert.ok(!over.ok && over.error.details.reason === "overflow" && !JSON.stringify(over).includes("Infinity"));
  // every test value outside the range: nothing can be checked, so nothing is returned
  pure.test_values = [tiny, tiny, tiny, tiny];
  const none = fixtureLibrary({ wide: false });
  none.site.overrides.set("formulas/tiny-values.json", JSON.stringify(rec));
  const refused: any = await none.lib.run("evaluate_formula", { id: "tiny-values", inputs: { x: "1" } });
  assert.ok(!refused.ok && refused.error.code === "needs_mpmath" && /could not be checked/.test(refused.error.message));
});

test("no evaluation result is ever zero by underflow, infinite or not a number, at any test point of the fixture records", async () => {
  const { lib } = fixtureLibrary({ wide: false });
  let answered = 0, refused = 0;
  for (const id of ["faxen-lamm-sedimentation-boundary", "blackbody", "kepler", "hall-factor", "haaland-friction-factor", "ackeret-supersonic-airfoil-lift"]) {
    const record = await fixtureRecord(id);
    for (const [form, part] of [["exact", "exact_definition"], ["most_exact", "most_exact_formula"]]) {
      const p = record.pure?.[part];
      if (!p?.python?.target) continue;
      for (const t of p.test_values ?? []) {
        const r: any = await lib.run("evaluate_formula", { id, form, inputs: t.at, digits: 15 });
        if (!r.ok) { refused++; assert.ok(["needs_mpmath", "timeout", "refused"].includes(r.error.code), JSON.stringify(r.error)); continue; }
        answered++;
        const got = Number(r.data.value), want = Number(t.value);
        assert.ok(Number.isFinite(got) && Number.isFinite(r.data.value_float), `${id}: ${r.data.value}`);
        assert.ok(Math.abs(got - want) <= 10 ** -(r.data.digits - 1) * Math.max(Math.abs(want), Math.abs(got)), `${id} ${JSON.stringify(t.at)}: ${r.data.value} against ${t.value}`);
      }
    }
  }
  assert.ok(answered > 100 && refused >= 5, `${answered} answered, ${refused} refused`);
});
