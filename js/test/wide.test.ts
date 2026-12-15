// The wide calculator (src/wide.ts): decimal arithmetic of any range, at two working precisions.
import assert from "node:assert/strict";
import { test } from "node:test";
import { exactDecimal } from "../src/actions.ts";
import { parse } from "../src/evaluate.ts";
import { Budget, buildWide, context, digitsAgreeing, showWide, WIDE_FUNCTIONS, wideCapable, wideToFloat } from "../src/wide.ts";
import { between, halfEven, showFloat } from "../src/rounding.ts";
import { fixtureLibrary } from "./helpers.ts";

// mpmath at 60 digits, printed to 45 (scripts: python -c "import mpmath ..."): [function, arguments, value]
const REFERENCE: [string, string[], string][] = [
  ["erfc", ["0.001"], "0.998871621209030763620051522343095187400753137"], ["erf", ["0.001"], "0.00112837879096923637994847765690481259924686321"],
  ["erfc", ["0.5"], "0.479500122186953462317253346108035471263548424"], ["erf", ["0.5"], "0.520499877813046537682746653891964528736451576"],
  ["erfc", ["1"], "0.157299207050285130658779364917390740703933002"], ["erf", ["1"], "0.842700792949714869341220635082609259296066998"],
  ["erfc", ["2.5"], "0.000406952017444958939564215739974912720348677404"], ["erf", ["2.5"], "0.999593047982555041060435784260025087279651323"],
  ["erfc", ["3.9"], "0.0000000347922485972317422783076351615136655548049542"], ["erf", ["3.9"], "0.999999965207751402768257721692364838486334445"],
  ["erfc", ["4"], "0.0000000154172579002800188521596734868840485721452536"], ["erf", ["4"], "0.999999984582742099719981147840326513115951428"],
  ["erfc", ["4.1"], "0.00000000670002765408489837272673380763418472022323755"], ["erf", ["4.1"], "0.99999999329997234591510162727326619236581528"],
  ["erfc", ["7"], "4.18382560777941439861401022389993225002961741e-23"], ["erf", ["7"], "0.99999999999999999999995816174392220585601386"],
  ["erfc", ["12.5"], "6.23194278197991100613954912908968736638002053e-70"], ["erfc", ["30"], "2.56465620375611160003339727750144714654888972e-393"],
  ["erfc", ["400000"], "4.25669612566021874505399376464344598440470178e-69487117111"],
  ["erfc", ["-0.7"], "1.67780119383741847297562880924415139671628817"], ["erf", ["-0.7"], "-0.677801193837418472975628809244151396716288174"],
  ["erfc", ["-5"], "1.99999999999846254020557196514981165651461662"], ["erf", ["-5"], "-0.999999999998462540205571965149811656514616621"],
  ["exp", ["1.25"], "3.4903429574618413761305460296722654826517344"], ["exp", ["-151234567890.125"], "1.97696166974294460162808954771554468778809756e-65680338308"],
  ["expm1", ["1e-30"], "1.0000000000000000000000000000005e-30"], ["log", ["2.5"], "0.91629073187415506518352721176801107145010122"],
  ["log1p", ["1e-25"], "9.9999999999999999999999995e-26"], ["log10", ["12345.678"], "4.09151494550920127465511054215611465493127606"],
  ["sqrt", ["2"], "1.41421356237309504880168872420969807856967188"], ["sin", ["1000000.5"], "0.141954699000744003525849424004470615292465428"],
  ["cos", ["0.5"], "0.877582561890372716116281582603829651991645197"], ["tan", ["1.5"], "14.1014199471717193876460836519877564456595436"],
  ["asin", ["0.5"], "0.523598775598298873077107230546583814032861567"], ["acos", ["-0.25"], "1.82347658193697527271697912863346241435077843"],
  ["atan", ["7.5"], "1.43824479449822259796140424793548158553861797"], ["sinh", ["3.5"], "16.5426272876349976249567315290124982237000338"],
  ["cosh", ["-3.5"], "16.5728246710573161256965178213761180687716944"], ["tanh", ["0.75"], "0.635148952387287319214434357312496495092481687"],
  ["asinh", ["2.5"], "1.64723114637109571062485861044361966350441443"], ["acosh", ["2.5"], "1.56679923697241107866405686258048349386208235"],
  ["atanh", ["0.75"], "0.972955074527656652552676371721589864818542365"], ["power", ["2.5", "1.75"], "4.97044205479406665733667297266783268808161819"],
  ["power", ["2.5", "-3"], "0.064"], ["power", ["7", "0.5"], "2.64575131106459059050161575363926042571025918"],
  ["power", ["7", "-2.5"], "0.00771356067365769851458197012722816450644390432"], ["atan2", ["1.5", "-2.5"], "2.60117315331920908301906501867090297406202115"],
  ["log", ["8", "3"], "1.89278926071437231129858134302828256289875692"],
];

test("every function of the wide calculator agrees with mpmath to 40 digits", () => {
  const ctx = context(44), budget = new Budget(1e9);
  const seen = new Set<string>();
  for (const [fn, args, want] of REFERENCE) {
    seen.add(fn);
    const names = args.map((_, i) => `x${i}`);
    const run = buildWide(parse(`def f(${names.join(", ")}):\n    return mp.${fn}(${names.join(", ")})\n`), ctx, budget);
    const got = run(Object.fromEntries(names.map((n, i) => [n, new ctx(args[i])])));
    const agree = digitsAgreeing(got, new ctx(want), 44);
    assert.ok(agree >= 40, `${fn}(${args.join(", ")}) = ${got.toString()} agrees with ${want} to ${agree} digits`);
  }
  // every function it claims is checked above, or is exact by construction
  const exact = ["mpf", "fabs", "re", "floor", "ceil", "sign", "nsum", "cbrt"];
  assert.deepEqual([...WIDE_FUNCTIONS].filter((f) => !seen.has(f) && !exact.includes(f)), []);
  const one = (source: string, x: string) => buildWide(parse(source), ctx, budget)({ x: new ctx(x) }).toString();
  assert.equal(one("def f(x):\n    return mp.floor(x) + mp.ceil(x) + mp.sign(x) + mp.fabs(x)\n", "-2.5"), "-3.5");
  assert.equal(one("def f(x):\n    return mp.nsum(lambda n: n * n, [mp.mpf(1), x])\n", "100"), "338350");
  assert.equal(one("def f(x):\n    return mp.cbrt(x)\n", "27"), "3");
  assert.equal(one("def f(x):\n    return mp.pi * x\n", "2").slice(0, 42), "6.2831853071795864769252867665590057683943");
  assert.equal(one("def f(x):\n    return mp.euler + mp.e * x\n", "0").slice(0, 40), "0.57721566490153286060651209008240243104");
});

test("what the record's arithmetic gives as a complex number, or has no value for, is refused", () => {
  const ctx = context(40), budget = new Budget(1e9);
  const run = (source: string, x: string) => buildWide(parse(source), ctx, budget)({ x: new ctx(x) });
  for (const [source, x] of [["def f(x):\n    return mp.sqrt(x)\n", "-1"], ["def f(x):\n    return mp.log(x)\n", "0"], ["def f(x):\n    return mp.power(x, mp.mpf(1) / 3)\n", "-8"],
    ["def f(x):\n    return mp.cbrt(x)\n", "-8"], ["def f(x):\n    return mp.asin(x)\n", "1.5"], ["def f(x):\n    return mp.acosh(x)\n", "0.5"], ["def f(x):\n    return mp.atanh(x)\n", "1"],
    ["def f(x):\n    return 1 / (x - x)\n", "2"], ["def f(x):\n    return mp.power(x - x, mp.mpf(-1))\n", "2"], ["def f(x):\n    return mp.log1p(x)\n", "-1"],
    ["def f(x):\n    return x + mp.inf\n", "2"], ["def f(x):\n    return mp.nsum(lambda n: x / n, [mp.mpf(1), mp.mpf(5) / 2])\n", "2"]] as const) {
    assert.throws(() => run(source, x), (e: any) => e.code === "evaluation_failed", source);
  }
  assert.throws(() => run("def f(x):\n    return mp.nsum(lambda n: mp.power(x, n), [mp.mpf(0), mp.inf])\n", "0.5"), (e: any) => e.code === "needs_mpmath");
  assert.throws(() => run("def f(x):\n    return mp.exp(mp.exp(mp.exp(x)))\n", "10"), (e: any) => e.code === "needs_mpmath" && e.details.reason === "overflow");
  // forms with a function it lacks are not its business
  assert.equal(wideCapable(parse("def f(x):\n    return mp.gamma(x)\n")), false);
  assert.equal(wideCapable(parse("def f(x):\n    return mp.quad(lambda t: t, [mp.mpf(0), x])\n")), false);
  assert.equal(wideCapable(parse("def f(x):\n    return mp.erfc(x) * mp.pi\n")), true);
  // work is counted: a budget that is spent stops the run
  assert.throws(() => buildWide(parse("def f(x):\n    return mp.nsum(lambda n: mp.exp(x / n), [mp.mpf(1), mp.mpf(5000)])\n"), ctx, new Budget(2000))({ x: new ctx(1) }),
    (e: any) => e.code === "timeout");
});

test("numbers are shown to the digits asked, and a float64 is read as the binary value it holds", () => {
  const ctx = context(40);
  assert.equal(showWide(new ctx("31554140.376779286088035676295489"), 30), "31554140.3767792860880356762955");
  assert.equal(showWide(new ctx("1.648015131341738857882125628190453e-65686426726"), 30), "1.64801513134173885788212562819e-65686426726");
  assert.equal(showWide(new ctx("0.00012345678"), 6), "0.000123457");
  assert.equal(showWide(new ctx("5.4532946381040655808752201238231e+452"), 12), "5.45329463810e+452");
  assert.equal(showWide(new ctx(0), 12), "0");
  assert.equal(wideToFloat(new ctx("1e-400")), null);
  assert.equal(wideToFloat(new ctx("1e400")), null);
  assert.equal(wideToFloat(new ctx("2.5")), 2.5);
  assert.equal(wideToFloat(new ctx(0)), 0);
  assert.equal(digitsAgreeing(new ctx("1.23456789"), new ctx("1.23456700"), 30), 6);
  assert.equal(digitsAgreeing(new ctx("2"), new ctx("2"), 30), 30);
  assert.equal(exactDecimal(0.1), "0.1000000000000000055511151231257827021181583404541015625");
  assert.equal(exactDecimal(3), "3");
  assert.equal(exactDecimal(-0.5), "-0.5");
  assert.equal(exactDecimal(2 ** 53), "9007199254740992");
  assert.equal(exactDecimal(1e22), "10000000000000000000000");
  assert.equal(exactDecimal(1e-7), "0.00000009999999999999999547481118258862586856139387236908078193664550781250".replace(/0+$/, ""));
  assert.ok(exactDecimal(1e-300).startsWith("1.000000000000000025059") && exactDecimal(1e-300).endsWith("e-300"));
  assert.ok(exactDecimal(5e-324).startsWith("4.940656458412465441765687928682213723650598") && exactDecimal(5e-324).endsWith("e-324"));
  assert.ok(exactDecimal(1.7976931348623157e308).startsWith("1.79769313486231570814527423731704356798070567") && exactDecimal(1.7976931348623157e308).endsWith("e+308"));
});

test("the wide calculator answers where double precision had to refuse, and says what it is", async () => {
  const { lib } = fixtureLibrary();
  const alone = fixtureLibrary({ wide: false }).lib;
  const tiny = { id: "faxen-lamm-sedimentation-boundary", inputs: { r: "0.06568421052631579", r_m: "0.061", s: "1e-11", w: "7000.0", D: "1e-10", t: "20000.0" } };
  const refused: any = await alone.run("evaluate_formula", tiny);
  assert.ok(!refused.ok && refused.error.code === "needs_mpmath" && refused.error.details.reason === "underflow");
  const r: any = await lib.run("evaluate_formula", tiny);
  assert.ok(r.ok, JSON.stringify(r.error));
  assert.equal(r.data.value, "2.81310862922884695416475840295e-65686175294");       // the Python package's value at these decimal inputs
  assert.equal(r.data.backend, "decimal");
  assert.equal(r.data.certainty, "computed, not proven");
  assert.match(r.data.certainty_note, /two working precisions \(\d+ and \d+ digits\).*not a proof/);
  assert.ok(!("value_float" in r.data) && r.data.self_check.passed === true && r.data.working_precision_digits.length === 2);
  // the same point given as numbers is the record's own test point, digit for digit
  const asNumbers: any = await lib.run("evaluate_formula", { id: tiny.id, inputs: { r: 0.06568421052631579, r_m: 0.061, s: 1e-11, w: 7000.0, D: 1e-10, t: 20000.0 } });
  assert.equal(asNumbers.data.value, "2.81364735384599909830000800979e-65686175294");
  assert.equal(asNumbers.data.inputs_read.r.read_as, "float64 value given");
  // overflow: an input no float64 can hold, and a result beyond it
  const big: any = await lib.run("evaluate_formula", { id: "kepler", inputs: { a: "1e400", M: "1.989e30", m: "5.972e24" }, digits: 12 });
  assert.ok(big.ok && big.data.value === "5.45329463810e+590" && big.data.digits === 12, JSON.stringify(big));
  assert.ok(big.data.warnings.some((w: string) => w.startsWith("a = 1.0000000e+400 is outside the record's stated range")));
  // digits lost to cancellation come back
  const lost: any = await lib.run("evaluate_formula", { id: "blackbody", inputs: { nu: "1e4", T: "3000" }, digits: 20 });
  assert.ok(lost.ok && lost.data.value.startsWith("9.217075122704983676") && lost.data.digits === 20);
  // a form with a function it lacks keeps its refusal, and proven digits are still the Python package's
  const special: any = await lib.run("evaluate_formula", { id: "debye-heat-capacity", inputs: { T: 2, Theta: 100 }, digits: 30 });
  assert.ok(special.ok ? special.data.backend === "float64" : ["timeout", "needs_mpmath", "refused"].includes(special.error.code));
  const proven: any = await lib.run("evaluate_formula", { ...tiny, proven: true });
  assert.ok(!proven.ok && proven.error.code === "refused" && proven.error.details.reason === "no ball arithmetic here" && /stoodfast\[arb\]/.test(proven.error.hint));
  // hostile inputs are refused as before
  for (const bad of ["__import__('os')", "1e", "0x10", "inf", "nan", "1e999999", "９"]) {
    const h: any = await lib.run("evaluate_formula", { id: "kepler", inputs: { a: bad, M: "1", m: "1" } });
    assert.ok(!h.ok && h.error.code === "invalid_input", bad);
  }
});

test("a budget too small for the wide calculator leaves the first answer in place", async () => {
  const { lib } = fixtureLibrary();
  lib.wideBudget = 5;
  const tiny: any = await lib.run("evaluate_formula", { id: "faxen-lamm-sedimentation-boundary", inputs: { r: "0.06568421052631579", r_m: "0.061", s: "1e-11", w: "7000.0", D: "1e-10", t: "20000.0" } });
  assert.ok(!tiny.ok && tiny.error.code === "needs_mpmath" && tiny.error.details.reason === "underflow");       // the refusal it had
  const fine: any = await lib.run("evaluate_formula", { id: "kepler", inputs: { a: "1.496e11", M: "1.989e30", m: "5.972e24" } });
  assert.ok(fine.ok && fine.data.backend === "float64" && fine.data.digits >= 13);                            // the digits it had
  lib.wideBudget = 400_000;
  lib.wideForMoreDigits = false;                                    // the hosted connector's setting: no extra work for extra digits
  const hosted: any = await lib.run("evaluate_formula", { id: "kepler", inputs: { a: "1.496e11", M: "1.989e30", m: "5.972e24" } });
  assert.ok(hosted.ok && hosted.data.backend === "float64");
  const stillWide: any = await lib.run("evaluate_formula", { id: "kepler", inputs: { a: "1e308", M: "1.989e30", m: "5.972e24" } });
  assert.ok(stillWide.ok && stillWide.data.backend === "decimal");
});

test("test values of version 2: inputs are decimals, and a row is held to the digits it states", async () => {
  const plant = (row: any, version = 2) => {
    const { lib, site } = fixtureLibrary();
    site.overrides.set("formulas/made-up.json", JSON.stringify({ id: "made-up", title: "x", accuracy: { status: "exact" }, pure: { exact_definition: {
      python: { target: "def f(x):\n    return mp.exp(x)" }, symbols: { x: {} }, test_values: [{ at: { x: "0.1" }, ...row }], ...(version ? { test_values_version: version } : {}) } } }));
    return (x: string, digits: number): Promise<any> => lib.run("evaluate_formula", { id: "made-up", inputs: { x }, digits }) as Promise<any>;
  };
  const right = { value: "1.10517091807564762481170782649", digits: 30, certainty: "proven" };
  for (const [x, backend] of [["2", "float64"], ["2000", "decimal"]]) {
    const digits = backend === "decimal" ? 20 : 14;
    const r = await plant(right)(x, digits);
    assert.ok(r.ok && r.data.backend === backend && r.data.self_check.passed === true && r.data.digits === digits, JSON.stringify(r));
    const short = await plant({ value: "1.1051709", digits: 8, certainty: "computed" })(x, digits);       // right to all it states: no refusal, no digit held back
    assert.ok(short.ok && short.data.digits === digits && !("beyond_stated" in short.data.self_check), JSON.stringify(short));
    assert.ok(!(await plant({ value: "1.1052709", digits: 8, certainty: "computed" })(x, digits)).ok);    // wrong in a digit it states
  }
  // in decimal arithmetic the value at the float64 number nearest to 0.1 (the old shape's value) is not the value at 0.1
  const float = { value: "1.10517091807564763094663882346" };
  const oldShape = await plant(float, 0)("2000", 20), newShape = await plant({ ...float, digits: 30, certainty: "proven" })("2000", 20);
  assert.ok(oldShape.ok && newShape.ok && oldShape.data.self_check.max_relative_difference < newShape.data.self_check.max_relative_difference, JSON.stringify([oldShape, newShape]));
});

test("the rounding rule for values shown: a half to the even digit", () => {
  // the exact value, the digits asked, what the rule gives
  const ties: [string, number, string][] = [["1.0000025", 7, "1.000002"], ["1.0000035", 7, "1.000004"], ["-1.0000025", 7, "-1.000002"], ["9.9999995", 7, "10.00000"],
    ["0.9999490168299375", 15, "0.999949016829938"], ["0.9999490168299365", 15, "0.999949016829936"]];
  const ctx = context(31);
  for (const [x, digits, want] of ties) {
    assert.equal(showFloat(Number(x), digits), want, x);
    assert.equal(showWide(new ctx(x).times(3).div(3), digits), want, x);
    const [m, k] = halfEven(BigInt(x.replace(".", "").replace(/^(-?)0+/, "$1")), digits);
    assert.equal(Number(`${m}e${k - x.split(".")[1].length}`), Number(want), x);
  }
  for (const x of [0.1, 123456.789, 5e-324, 1.7976931348623157e308, 1e21, -2.5e-7]) for (const d of [6, 10, 15, 17]) assert.equal(showFloat(x, d), x.toPrecision(d));
  assert.deepEqual(between(1249n, 1251n, 2), { m: 12n, k: 2, same: false });
  assert.deepEqual(between(9949n, 9951n, 2), { m: 10n, k: 3, same: false });
  assert.equal(between(1249n, 1351n, 2), null);
});
