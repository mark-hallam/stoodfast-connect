/**
 * The wide calculator: a pure form evaluated in decimal arithmetic of any range and many digits.
 *
 * Double precision holds about 15 digits between 2.2e-308 and 1.8e308. A value outside that range, or one whose
 * digits cancel on the way, used to be refused. Here the same checked tree is interpreted over decimal numbers
 * (vendor/decimal.mjs: decimal.js 10.6.0, MIT, pinned and vendored, exponents to 9e15), at two working
 * precisions. The digits on which the two runs agree are the digits shown; nothing else is. That is a
 * computation that checks itself, not a proof: results say "computed, not proven". Proven digits come from the
 * Python package (pip install 'stoodfast[arb]').
 *
 * Elementary functions come from decimal.js. Two special functions are added, each with a stated truncation
 * bound (see erfc below): erf and erfc of a real argument. Anything else (gamma, Bessel, integrals, root
 * searches, infinite sums) is not computed here and the caller keeps its refusal.
 *
 * Work is counted, not timed: on Cloudflare Workers the clock does not advance while code runs, so every
 * operation adds its cost in units (one unit is about one decimal multiplication at 40 digits) and the run stops
 * when the budget given is spent.
 */
import Decimal from "./vendor/decimal.mjs";
import type { Node, Parsed } from "./evaluate.ts";
import { NUMBER_RE } from "./evaluate.ts";
import { invalid, StoodfastError } from "./spec.ts";

export type Wide = Decimal;
type D = typeof Decimal;
type Fn = (...args: any[]) => any;

/** mp.<name> functions this calculator has. A form that uses any other is not evaluated here. */
export const WIDE_FUNCTIONS = new Set([
  "mpf", "power", "exp", "expm1", "log", "log10", "log1p", "sqrt", "cbrt", "sin", "cos", "tan", "asin", "acos", "atan", "atan2",
  "sinh", "cosh", "tanh", "asinh", "acosh", "atanh", "fabs", "re", "floor", "ceil", "sign", "erf", "erfc", "nsum",
]);
const WIDE_CONSTANTS = new Set(["pi", "e", "euler", "inf"]);
const EULER = "0.577215664901532860606512090082402431042159335939923598805767234884867726777664670936947063291746749514631447249807082481";
const INV_SQRT_PI = "0.564189583547756286948079451560772585844050629328998856844085721710642468441493414486743660202107363443028347906361707352";
export const WIDE_DIGITS_MAX = 100;                                  // the constants above carry 120

export const wideCapable = (parsed: Parsed): boolean =>
  [...parsed.mpNames].every((n) => WIDE_FUNCTIONS.has(n) || WIDE_CONSTANTS.has(n));

const failed = (why: string) => new StoodfastError("evaluation_failed", `the formula cannot be evaluated at these inputs (${why})`,
  "check the inputs against the record's stated ranges");

/** What a run may spend. One unit is about one multiplication at 40 digits; cost grows with the square of the digits. */
export class Budget {
  spent = 0;
  private scale = 1;
  readonly limit: number;
  constructor(limit: number) { this.limit = limit; }
  precision(digits: number): void { this.scale = Math.max(0.4, (digits / 40) ** 2); }
  add(units: number): void {
    this.spent += units * this.scale;
    if (this.spent > this.limit) {
      throw new StoodfastError("timeout", "this formula needs more computing at high precision than this server allows for one request, so it was stopped",
        "use the Python package (pip install 'stoodfast[mpmath,arb]'; stoodfast eval <id> name=value), which has no such limit");
    }
  }
}

export function context(digits: number): D {
  return Decimal.clone({ precision: digits, rounding: Decimal.ROUND_HALF_EVEN, minE: -9e15, maxE: 9e15, toExpNeg: -7, toExpPos: 21 });
}

/** A caller's input: a decimal string is that exact decimal; a number is the float64 value it holds, exactly. */
export function readWide(name: string, value: unknown, ctx: D, exact: (x: number) => string, maxChars = 400): Wide {
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw invalid(`input '${name}' must be finite`);
    return new ctx(exact(value));
  }
  if (typeof value !== "string") throw invalid(`input '${name}' must be a number or a decimal string`);
  const text = value.trim();
  if (text.length > maxChars) throw invalid(`input '${name}' is too long (limit ${maxChars} characters)`);
  if (!NUMBER_RE.test(text)) {
    throw invalid(`input '${name}' is not a decimal number: ${JSON.stringify(text.slice(0, 40))}`, "use forms like 3, 0.00012 or 1.2e-4");
  }
  return new ctx(text);
}

/**
 * erfc(x) for x >= 4, by its continued fraction
 *     erfc(x) = exp(-x^2) / sqrt(pi) * 1 / (x + (1/2) / (x + 1 / (x + (3/2) / (x + 2 / (x + ...)))))
 * Every partial numerator and denominator is positive, so the convergents lie alternately below and above the
 * limit: the value is between any two neighbours. It stops when two neighbours agree to the working precision;
 * the truncation error is then smaller than their difference.
 */
function erfcFraction(x: Wide, ctx: D, budget: Budget): Wide {
  // forward recurrence A_n = x A_(n-1) + (n/2) A_(n-2), the same for B_n; convergent A_n / B_n
  let a0 = new ctx(0), a1 = new ctx(1), b0 = new ctx(1), b1 = x;
  let last = a1.div(b1);
  const tiny = new ctx(10).pow(-(ctx.precision - 2));
  for (let n = 1; n <= 2000; n++) {
    budget.add(8);
    const half = new ctx(n).div(2);
    const a2 = x.times(a1).plus(half.times(a0)), b2 = x.times(b1).plus(half.times(b0));
    a0 = a1; a1 = a2; b0 = b1; b1 = b2;
    const next = a1.div(b1);
    if (next.minus(last).abs().lte(next.abs().times(tiny))) {
      budget.add(60);
      return x.times(x).neg().exp().times(INV_SQRT_PI).times(next);
    }
    last = next;
    if (b1.e > 1e6) { a0 = a0.div(b1); a1 = a1.div(b1); b0 = b0.div(b1); b1 = new ctx(1); }   // keep the numbers small
  }
  throw failed("erfc did not settle");
}

/**
 * erf(x) for |x| < 4, by its Taylor series  erf(x) = 2/sqrt(pi) * sum (-1)^k x^(2k+1) / (k! (2k+1)).
 * The terms alternate in sign and, once k > x^2, fall in size, so the truncation error is smaller than the first
 * term left out; the series runs until that term is below the working precision. The terms first grow to about
 * exp(x^2), which costs that many digits, so the sum is made with 0.44 x^2 + 8 digits more.
 */
function erfSeries(x: Wide, ctx: D, budget: Budget): Wide {
  const x2n = x.times(x).toNumber();
  const work = context(ctx.precision + Math.ceil(0.44 * x2n) + 8);
  const xw = new work(x), xx = xw.times(xw);
  let power = xw, sum = xw;                                          // power = x^(2k+1) / k!
  const tiny = new work(10).pow(-(ctx.precision + 4));
  for (let k = 1; k <= 4000; k++) {
    budget.add(5);
    power = power.times(xx).div(k).neg();
    const term = power.div(2 * k + 1);
    sum = sum.plus(term);
    if (k > x2n && term.abs().lte(sum.abs().times(tiny))) return new ctx(sum.times(2).times(INV_SQRT_PI));
  }
  throw failed("erf did not settle");
}

function erfc(x: Wide, ctx: D, budget: Budget): Wide {
  if (x.isNegative()) return new ctx(2).minus(erfc(x.neg(), ctx, budget));
  if (x.gte(4)) return erfcFraction(x, ctx, budget);
  // 1 - erf(x) cancels up to x^2 / 2.3 digits for x < 4 (erfc(4) is 1.5e-8): the series is made with that many more
  const more = context(ctx.precision + 10);
  return new ctx(new more(1).minus(erfSeries(new more(x), more, budget)));
}

function erf(x: Wide, ctx: D, budget: Budget): Wide {
  if (x.abs().lt(4)) return erfSeries(x, ctx, budget);
  const tail = erfcFraction(x.abs(), ctx, budget);                   // 1 - erfc(|x|), with the sign of x
  return x.isNegative() ? tail.minus(1) : new ctx(1).minus(tail);
}

function functionTable(ctx: D, budget: Budget): Record<string, Fn> {
  const num = (x: unknown): Wide => {
    if (!(x instanceof Decimal)) throw failed("a function was given something that is not a number");
    return x as Wide;
  };
  const wrap = (g: (...a: Wide[]) => Wide, arity: number[], cost: number): Fn => (...args) => {
    if (!arity.includes(args.length)) throw failed("a function was called with the wrong number of values");
    budget.add(cost);
    const out = g(...args.map(num));
    if (out.isNaN()) throw failed("the result is not a real number");
    return out;
  };
  // exp(x) - 1 and log(1 + x) for a small x lose the digits x is short of 1 by: they are made with that many more
  const fine = (x: Wide): D => context(ctx.precision + Math.min(400, Math.max(0, -x.e)) + 4);
  const power = (a: Wide, b: Wide): Wide => {
    if (b.isInteger() && b.abs().lte(1e9)) {
      if (a.isZero() && b.isNegative()) throw failed("division by zero");
      budget.add(3 + 2 * Math.log2(1 + Math.abs(b.toNumber())));
      return a.pow(b);
    }
    if (a.isNegative()) throw failed("a negative number raised to a fractional power");
    if (a.isZero()) {
      if (b.isNegative()) throw failed("division by zero");
      return new ctx(0);
    }
    const twice = b.times(2);
    if (twice.isInteger() && twice.abs().lte(1e6)) {                 // a half-integer power: a square root and a whole power
      budget.add(14 + 2 * Math.log2(1 + Math.abs(twice.toNumber())));
      return a.sqrt().pow(twice);
    }
    budget.add(90);
    return a.pow(b);
  };
  return {
    mpf: wrap((x) => x, [1], 0),
    power: (a: unknown, b: unknown) => {
      const out = power(num(a), num(b));
      if (out.isNaN()) throw failed("the result is not a real number");
      return out;
    },
    // exp of a large argument costs decimal.js more, about in step with the argument's number of digits
    exp: wrap((x) => { if (x.e > 1) budget.add(16 * x.e); return x.exp(); }, [1], 45),
    expm1: wrap((x) => { const w = fine(x); return new ctx(new w(x).exp().minus(1)); }, [1], 60),
    log: wrap((x, b) => {
      if (!x.isPositive() || x.isZero() || (b !== undefined && (!b.isPositive() || b.isZero()))) throw failed("the logarithm of a number that is not positive");
      return b === undefined ? x.ln() : x.ln().div(b.ln());
    }, [1, 2], 60),
    log10: wrap((x) => { if (!x.isPositive() || x.isZero()) throw failed("the logarithm of a number that is not positive"); return Decimal.log10.call(ctx, x) as Wide; }, [1], 60),
    log1p: wrap((x) => {
      if (x.lte(-1)) throw failed("the logarithm of a number that is not positive");
      const w = fine(x);
      return new ctx(new w(x).plus(1).ln());
    }, [1], 70),
    sqrt: wrap((x) => { if (x.isNegative()) throw failed("the square root of a negative number"); return x.sqrt(); }, [1], 10),
    cbrt: wrap((x) => { if (x.isNegative()) throw failed("the cube root of a negative number (a complex number in the record's arithmetic)"); return x.cbrt(); }, [1], 25),
    sin: wrap((x) => x.sin(), [1], 85), cos: wrap((x) => x.cos(), [1], 85), tan: wrap((x) => x.tan(), [1], 130),
    asin: wrap((x) => { if (x.abs().gt(1)) throw failed("asin of a number beyond 1"); return x.asin(); }, [1], 500),
    acos: wrap((x) => { if (x.abs().gt(1)) throw failed("acos of a number beyond 1"); return x.acos(); }, [1], 500),
    atan: wrap((x) => x.atan(), [1], 320),
    atan2: wrap((y, x) => ctx.atan2(y, x), [2], 340),
    sinh: wrap((x) => x.sinh(), [1], 100), cosh: wrap((x) => x.cosh(), [1], 100), tanh: wrap((x) => x.tanh(), [1], 120),
    asinh: wrap((x) => x.asinh(), [1], 120),
    acosh: wrap((x) => { if (x.lt(1)) throw failed("acosh of a number below 1"); return x.acosh(); }, [1], 120),
    atanh: wrap((x) => { if (x.abs().gte(1)) throw failed("atanh of a number beyond 1"); return x.atanh(); }, [1], 120),
    fabs: wrap((x) => x.abs(), [1], 1), re: wrap((x) => x, [1], 0),
    floor: wrap((x) => x.floor(), [1], 1), ceil: wrap((x) => x.ceil(), [1], 1),
    sign: wrap((x) => new ctx(x.isZero() ? 0 : x.isNegative() ? -1 : 1), [1], 1),
    erf: wrap((x) => erf(x, ctx, budget), [1], 10), erfc: wrap((x) => erfc(x, ctx, budget), [1], 10),
    nsum: (f: any, limits: any) => {
      if (typeof f !== "function" || !Array.isArray(limits) || limits.length !== 2) throw failed("a sum without two limits");
      if (limits.some((l) => typeof l === "number")) {
        throw new StoodfastError("needs_mpmath", "an infinite sum is not computed in this arithmetic",
          "use the Python package (pip install 'stoodfast[mpmath]'; stoodfast eval <id> name=value)");
      }
      const first = num(limits[0]), last = num(limits[1]);
      if (!first.isInteger() || !last.isInteger()) throw failed("a sum whose limits are not whole numbers");
      if (last.minus(first).gt(100_000)) throw failed("a sum of more than a hundred thousand terms");
      let total: Wide = new ctx(0);
      for (let n = first.toNumber(); n <= last.toNumber(); n++) { budget.add(1); total = total.plus(num(f(new ctx(n)))); }
      return total;
    },
  };
}

/** Turn a checked tree into a function of a name -> decimal environment, at the precision of ctx. Nothing is executed. */
export function buildWide(parsed: Parsed, ctx: D, budget: Budget): (env: Record<string, Wide>) => Wide {
  if (!wideCapable(parsed)) throw failed("a function this arithmetic does not have");
  const table = functionTable(ctx, budget);
  const constants: Record<string, Wide | number> = {
    pi: Decimal.acos.call(ctx, -1) as Wide, e: new ctx(1).exp(), euler: new ctx(EULER), inf: Infinity,
  };
  type Env = Record<string, Wide>;
  const comp = (node: Node): ((env: Env) => any) => {
    switch (node.t) {
      case "num": { const v = new ctx(node.v); return () => v; }
      case "name": { const id = node.id; return (env) => env[id]; }
      case "const": { const v = constants[node.name]; return () => v; }
      case "neg": { const x = comp(node.x); return (env) => { const v = x(env); return typeof v === "number" ? -v : v.neg(); }; }
      case "bin": {
        const l = comp(node.l), r = comp(node.r);
        const both = (env: Env): [Wide, Wide] => {
          const a = l(env), b = r(env);
          if (!(a instanceof Decimal) || !(b instanceof Decimal)) throw failed("infinity inside the arithmetic");
          return [a as Wide, b as Wide];
        };
        switch (node.op) {
          case "+": return (env) => { const [a, b] = both(env); budget.add(1); return a.plus(b); };
          case "-": return (env) => { const [a, b] = both(env); budget.add(1); return a.minus(b); };
          case "*": return (env) => { const [a, b] = both(env); budget.add(2); return a.times(b); };
          case "/": return (env) => {
            const [a, b] = both(env);
            if (b.isZero()) throw failed("division by zero");
            budget.add(3);
            return a.div(b);
          };
          default: return (env) => { const [a, b] = both(env); return table.power(a, b); };
        }
      }
      case "call": {
        const fn = table[node.fn];
        const parts = node.args.map(comp);
        return (env) => fn(...parts.map((p) => p(env)));
      }
      case "lambda": {
        const names = node.params, body = comp(node.body);
        return (env) => (...values: Wide[]) => {
          const inner: Env = { ...env };
          for (let i = 0; i < names.length; i++) inner[names[i]] = values[i];
          return body(inner);
        };
      }
      case "list": { const items = node.items.map(comp); return (env) => items.map((p) => p(env)); }
    }
  };
  const body = comp(parsed.body);
  const names = parsed.args;
  return (values) => {
    const env: Env = Object.create(null);
    for (const n of names) {
      if (!(values[n] instanceof Decimal)) throw invalid("missing values for: " + names.filter((x) => !(values[x] instanceof Decimal)).join(", "));
      env[n] = values[n];
    }
    let out: unknown;
    try {
      out = body(env);
    } catch (e) {
      if (e instanceof StoodfastError) throw e;
      if (e instanceof RangeError) throw failed("the expression is nested too deeply");
      throw failed((e as Error)?.message?.slice(0, 80) ?? "error");
    }
    if (!(out instanceof Decimal)) throw failed("the formula did not produce a number");
    const v = out as Wide;
    if (v.isNaN()) throw failed("the result is not a real number");
    if (!v.isFinite()) throw new StoodfastError("needs_mpmath", "the value at these inputs is beyond the range of this arithmetic (10 to the power 9e15); no value is returned",
      "use the Python package (pip install 'stoodfast[mpmath,arb]'), which has no such range", { reason: "overflow" });
    return v;
  };
}

/**
 * A constant's definition from the constants table, in decimal arithmetic: a decimal number, or an
 * arithmetic expression in other constants and pi (for example 'h/(2*pi)').
 */
export function wideConstant(expr: string, known: Record<string, Wide>, ctx: D, budget: Budget, parse: (source: string) => Parsed): Wide {
  const text = String(expr).trim();
  if (NUMBER_RE.test(text)) return new ctx(text);
  if (text.length > 200 || !/^[A-Za-z0-9_+\-*/^(). ]+$/.test(text)) throw new StoodfastError("refused", "constant definition refused");
  const names = [...new Set(text.match(/(?<![0-9.A-Za-z_])[A-Za-z_][A-Za-z0-9_]*/g) ?? [])].filter((n) => n !== "pi");
  for (const n of names) if (!(n in known)) throw new StoodfastError("refused", `constant definition: unknown name ${JSON.stringify(n.slice(0, 40))}`);
  const source = `def c(${names.join(", ")}):\n    return ${text.replace(/\^/g, "**").replace(/(?<![0-9.A-Za-z_])pi(?![A-Za-z0-9_])/g, "mp.pi")}\n`;
  return buildWide(parse(source), ctx, budget)(Object.fromEntries(names.map((n) => [n, known[n]])));
}

/** How many leading digits two values share: floor(-log10 of their relative difference); `cap` when they are equal. */
export function digitsAgreeing(a: Wide, b: Wide, cap: number): number {
  if (a.eq(b)) return cap;
  const scale = Decimal.max(a.abs(), b.abs());
  if (scale.isZero()) return cap;
  const gap = a.minus(b).abs().div(scale);
  return Math.max(0, Math.min(cap, -(gap.e + 1)));
}

/** The value to `digits` significant digits by the rounding rule of rounding.ts (from some digits more than are shown), written out when of ordinary size and with an exponent otherwise. */
export function showWide(v: Wide, digits: number): string {
  if (v.isZero()) return "0";
  const working = (v.constructor as D).precision, first = Math.max(digits, Math.min(digits + 8, working - 3));
  const rounded = v.toSignificantDigits(first, Decimal.ROUND_HALF_EVEN).toSignificantDigits(digits, Decimal.ROUND_HALF_EVEN);
  return rounded.e >= -6 && rounded.e <= 20 ? rounded.toFixed(Math.max(0, digits - 1 - rounded.e)) : rounded.toExponential(digits - 1);
}

/** The value as a float64 when float64 can hold it in full, else null. */
export function wideToFloat(v: Wide): number | null {
  const x = v.toNumber();
  return Number.isFinite(x) && (x !== 0 || v.isZero()) && (x === 0 || Math.abs(x) >= 2.2250738585072014e-308) ? x : null;
}

/**
 * Run the decimal arithmetic once, so that its code is compiled before the first request needs it. A serverless
 * host calls this while it starts (outside any request): the first decimal answer then costs about what later ones
 * do, instead of several times more. It computes nothing that is kept.
 */
export function warmUpWide(parse: (source: string) => Parsed, rounds = 6): void {
  const form = parse("def f(x, y):\n    return mp.exp(mp.mpf(-1) * x) * mp.power(x, y) / (mp.mpf(1) + mp.exp(x * y)) + mp.log(x) * mp.sqrt(y) + mp.power(x, mp.mpf(3)) * mp.power(y, mp.mpf(-1) / 2) + mp.mpf(-1) * mp.sinh(x) / mp.cosh(y) + mp.sin(x) * mp.cos(y) + mp.erfc(x) + mp.expm1(y / 1000)\n");
  const budget = new Budget(1e9);
  for (let i = 0; i < rounds; i++) {
    for (const digits of [21, 31]) {
      const ctx = context(digits);
      budget.precision(digits);
      const v = buildWide(form, ctx, budget)({ x: new ctx(`${1 + i}.37${i}e${i % 2 ? "2" : "-1"}`), y: new ctx(`0.${3 + i}1`) });
      digitsAgreeing(v, v.plus(1), digits);
      showWide(v, 15);
      wideToFloat(v);
    }
  }
}

