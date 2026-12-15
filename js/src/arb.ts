/**
 * Proven digits: a pure form evaluated in ball arithmetic, the way the Python package does it
 * (python/src/stoodfast/proven.py; this file follows it step by step, and the conformance cases hold the two together).
 *
 * Every number is a ball that is guaranteed to contain the true value, and every step returns a ball that contains
 * every value the step could give, so the final ball is a proof of the digits it pins down. When it is too wide the
 * working precision is raised and the form is evaluated again. The arithmetic is Arb, part of FLINT (LGPL-3.0-or-later),
 * compiled to one WebAssembly file that is NOT in this package: whoever has the file (wasm/README.md in the source
 * repository says where to get it and how to build it) hands it over as `prover: new Prover(module)`. This file is
 * Apache-2.0 and contains no part of FLINT.
 *
 * A result is called proven only when every step was such a ball operation. An integral, an infinite sum, a function
 * with no rigorous counterpart, or a proof that needs more work than was allowed ends in NotProvable with the reason,
 * and the caller computes the value the ordinary way and says "computed, not proven".
 *
 * Work is counted, not timed: on Cloudflare Workers the clock stands still while code runs. The engine spends one unit
 * of fuel each time a function of the library is entered, and stops when the fuel is gone.
 */
import type { Node, Parsed } from "./evaluate.ts";
import { ballLayout, between, TIE_DIGITS } from "./rounding.ts";
import { invalid, StoodfastError } from "./spec.ts";

/** Why no proof could be had here. The caller computes the value another way and passes the reason on. */
export class NotProvable extends Error {
  /** True when only the work allowed was too small: the same request would succeed with more. */
  readonly outOfWork: boolean;
  constructor(why: string, outOfWork = false) { super(why); this.name = "NotProvable"; this.outOfWork = outOfWork; }
}
const OUT_OF_WORK = "the proof needs more processor time than this server allows for one request; the Python package has no such limit";
class OutOfFuel extends Error {}

type P = number;                                                      // the address of a value inside the engine
type Exports = Record<string, (...args: any[]) => any> & { memory: WebAssembly.Memory };

/** A value: a complex ball held by the engine. Infinity (a plain number) appears only as a limit of a sum. */
export class Ball {
  readonly p: P;
  constructor(p: P) { this.p = p; }
}
type Value = any;                                                     // Ball, or Infinity, or a lambda, or a list
type Fn = (...args: Value[]) => Value;

/** Memory the engine may take on beyond what it had when it was ready, before it is put back (tables grow with use). */
const MEMORY_SLACK = 16 * 1024 * 1024;

/**
 * The engine, running. Its whole state is its memory and the place of its stack, so a copy of both, taken when it was
 * ready (`remember`), puts it back exactly as it was after an evaluation was stopped half-way: cheaper than starting
 * another, and the constants and code it has prepared stay ready.
 */
export class Engine {
  private readonly module: WebAssembly.Module;
  private live: Exports | null = null;
  private stopped = false;
  private ready: { memory: Uint8Array; stack: number } | null = null;
  /** How often it was started, and how often put back (tests read them). */
  starts = 0;
  restores = 0;
  constructor(module: WebAssembly.Module) { this.module = module; }

  private start(): Exports {
    const stop = (why: () => Error) => () => { this.stopped = true; throw why(); };
    const gone = () => new Error("the arithmetic library stopped");
    const imports: WebAssembly.Imports = {
      env: {
        out_of_fuel: stop(() => new OutOfFuel()), library_error: stop(gone), emscripten_notify_memory_growth: () => {},
        // the C library's doors to the outside (files, the clock): nothing is behind them
        __syscall_unlinkat: () => -1, __syscall_rmdir: () => -1,
      },
      wasi_snapshot_preview1: { proc_exit: stop(gone), fd_close: () => 8, fd_read: () => 8, fd_write: () => 8, fd_seek: () => 8, clock_time_get: () => 8 },
    };
    const x = new WebAssembly.Instance(this.module, imports).exports as unknown as Exports;
    x.set_fuel(2_000_000_000);
    (x as Dict)._initialize?.();
    x.start();
    this.starts++;
    this.known = readText(x, x.library_version());
    return x;
  }
  /** Take the copy that a stopped engine is put back to: the engine as it is now, with no values in it. */
  remember(): void {
    const x = this.open(2_000_000_000);
    this.ready = { memory: new Uint8Array(x.memory.buffer).slice(0, x.heap_top()), stack: x.stack_place() };
  }
  /** The engine, ready for one evaluation that may spend `fuel` units, with no values in it. */
  open(fuel: number): Exports {
    if (this.live && this.ready && !this.stopped && this.live.heap_top() > this.ready.memory.length + MEMORY_SLACK) this.stopped = true;
    if (this.live && this.stopped && this.ready) {
      const top = this.live.heap_top(), all = new Uint8Array(this.live.memory.buffer);
      all.set(this.ready.memory);
      if (top > this.ready.memory.length) all.fill(0, this.ready.memory.length, top);
      this.live.stack_back_to(this.ready.stack);
      this.restores++;
    } else if (!this.live || this.stopped) this.live = this.start();
    this.stopped = false;
    this.live.release(0);
    this.live.set_fuel(Math.max(0, Math.min(2_000_000_000, Math.floor(fuel))));
    return this.live;
  }
  /** Called with whatever an evaluation threw: an engine that may have been stopped inside a step is put back before it is used again. */
  settle(e: unknown): void {
    if (e instanceof OutOfFuel || e instanceof WebAssembly.RuntimeError || e instanceof RangeError) this.stopped = true;
  }
  /** The version of FLINT inside, read once when the engine first starts. */
  get version(): string {
    if (this.known === undefined) this.open(0);
    return this.known!;
  }
  private known: string | undefined;
}
type Dict = Record<string, any>;

function readText(x: Exports, at: number): string {
  const bytes = new Uint8Array(x.memory.buffer);
  let end = at;
  while (bytes[end] !== 0) end++;
  let out = "";
  for (let i = at; i < end; i++) out += String.fromCharCode(bytes[i]);
  return out;
}
function writeText(x: Exports, text: string): void {
  const at = x.text_buffer(), bytes = new Uint8Array(x.memory.buffer);
  if (text.length >= x.text_size()) throw invalid("a number is too long");
  for (let i = 0; i < text.length; i++) bytes[at + i] = text.charCodeAt(i);
  bytes[at + text.length] = 0;
}

const DECIMAL = /^([+-]?)([0-9]*)(?:\.([0-9]*))?(?:[eE]([+-]?[0-9]{1,12}))?$/;

/** The whole number n (as text) times 10**exp10 as decimal text, exactly. Same layout as the Python package's. */
export function scientific(n: string, exp10: number): string {
  const sign = n.startsWith("-") ? "-" : "", digits = sign ? n.slice(1) : n;
  if (/^0*$/.test(digits)) return "0";
  const lead = digits.length - 1 + exp10;
  if (lead >= -7 && lead <= 20) {
    if (exp10 >= 0) return sign + digits + "0".repeat(exp10);
    if (lead >= 0) return sign + digits.slice(0, lead + 1) + "." + digits.slice(lead + 1);
    return sign + "0." + "0".repeat(-lead - 1) + digits;
  }
  const rest = digits.slice(1).replace(/0+$/, "");
  return sign + digits[0] + (rest ? "." + rest : "") + "e" + (lead < 0 ? "-" : "+") + Math.abs(lead);
}

const MAX_SUM_TERMS = 2_000_000;
/** Functions of one value that are entire, or meromorphic (a pole gives a ball that is not finite). */
const PLAIN: Record<string, string> = {
  exp: "f_exp", expm1: "f_expm1", sin: "f_sin", cos: "f_cos", tan: "f_tan", sinh: "f_sinh", cosh: "f_cosh", tanh: "f_tanh",
  sec: "f_sec", csc: "f_csc", cot: "f_cot", sech: "f_sech", csch: "f_csch", coth: "f_coth", sinc: "f_sinc",
  cospi: "f_cospi", sinpi: "f_sinpi", gamma: "f_gamma", digamma: "f_digamma", erf: "f_erf", erfc: "f_erfc", erfi: "f_erfi",
  altzeta: "f_eta", airyai: "f_airy_ai", airybi: "f_airy_bi", si: "f_si", fresnels: "f_fresnel_s", fresnelc: "f_fresnel_c",
};
/** Functions of one value with a branch cut: [engine function, the question that says the value is clear of the cut]. */
const CUT: Record<string, [string, string]> = {
  asin: ["f_asin", "off_real_cuts"], acos: ["f_acos", "off_real_cuts"], atanh: ["f_atanh", "off_real_cuts"],
  atan: ["f_atan", "off_imaginary_cuts"], asinh: ["f_asinh", "off_imaginary_cuts"],
  loggamma: ["f_lgamma", "off_negative_axis"], ei: ["f_ei", "off_negative_axis"], ci: ["f_ci", "off_negative_axis"],
};
/** How many values each function takes (the ones not listed take one). */
const ARITY: Record<string, number[]> = {
  power: [2], log: [1, 2], root: [2], beta: [2], polygamma: [2], lerchphi: [3], struveh: [2], struvel: [2], ber: [2], bei: [2],
  ker: [2], kei: [2], ff: [2], rf: [2], binomial: [2], zeta: [1, 2], polylog: [2], lambertw: [1, 2], besselj: [2], bessely: [2],
  besseli: [2], besselk: [2], hankel1: [2], hankel2: [2], expint: [2], gammainc: [1, 2, 3], ellipe: [1, 2], ellipf: [2],
  ellippi: [2, 3], agm: [1, 2], hyp0f1: [2], hyp1f1: [3], hyp2f1: [4], hyperu: [3], legendre: [2], hermite: [2], chebyt: [2],
  chebyu: [2], laguerre: [2, 3], atan2: [2], quad: [2], nsum: [2], nprod: [2], findroot: [2],
};
const failed = (why: string) => new NotProvable(`the formula cannot be evaluated at these inputs (${why})`);

export class ArbBackend {
  readonly name = "arb";
  readonly x: Exports;
  readonly digits: number;
  readonly bits: number;
  private analytic = false;                  // true while a root search needs the function shown analytic near the root
  private pending: NotProvable | null = null;
  rootSearches = 0;
  private readonly functions: Record<string, Fn>;

  constructor(x: Exports, digits: number, bits: number) {
    this.x = x;
    this.digits = digits;
    this.bits = bits;
    x.set_precision(bits);
    this.functions = this.table();
  }

  // ---- numbers
  private b(p: P): Ball { return new Ball(p); }
  private nan(): Ball { return this.b(this.x.not_a_number()); }
  ball(v: Value): Ball {
    if (v instanceof Ball) return v;
    if (v === Infinity || v === -Infinity) throw new NotProvable("infinity inside the arithmetic (only a limit of a sum or an integral may be infinite)");
    throw new NotProvable("a value that is not a number");
  }
  int(n: number): Ball { return this.b(this.x.from_double(n)); }
  /** The exact number a decimal text names (never a float on the way). */
  fromText(source: string): Ball {
    const m = DECIMAL.exec(String(source).trim());
    if (!m || !(m[2] || m[3])) throw invalid(`not a decimal number: ${JSON.stringify(String(source).slice(0, 40))}`);
    const digits = ((m[2] || "") + (m[3] || "")).replace(/^0+(?=.)/, "");
    writeText(this.x, (m[1] === "-" ? "-" : "") + digits);
    return this.b(this.x.from_decimal(Number(m[4] || 0) - (m[3] || "").length));
  }
  /** The binary value of a float64, exactly. */
  fromFloat(v: number): Ball { return this.b(this.x.from_double(v)); }
  literal(node: { v: number; s?: string }): Ball {
    return Number.isSafeInteger(node.v) && /^[0-9]+$/.test(node.s ?? "") ? this.int(node.v) : this.fromText(node.s ?? String(node.v));
  }
  constant(name: string): Value {
    if (name === "inf") return Infinity;
    const fn = ({ pi: "const_pi", e: "const_e", euler: "const_euler", catalan: "const_catalan" } as Dict)[name];
    if (!fn) throw new NotProvable(`the constant mp.${name} has no rigorous counterpart here`);
    return this.b(this.x[fn]());
  }

  // ---- arithmetic
  add(a: Ball, b: Ball): Ball { return this.b(this.x.add(a.p, b.p)); }
  sub(a: Ball, b: Ball): Ball { return this.b(this.x.sub(a.p, b.p)); }
  mul(a: Ball, b: Ball): Ball { return this.b(this.x.mul(a.p, b.p)); }
  div(a: Ball, b: Ball): Ball { return this.b(this.x.divide(a.p, b.p)); }
  neg(a: Ball): Ball { return this.b(this.x.neg(a.p)); }
  pow(a: Ball, b: Ball): Ball {
    const n = this.whole(b);
    if (n !== null && Math.abs(n) <= 1e9) return this.b(this.x.power(a.p, b.p));   // a whole power: no logarithm, no cut
    return this.b(this.analytic ? this.x.power_analytic(a.p, b.p) : this.x.power(a.p, b.p));
  }
  /** The whole number an exact real ball is (infinite when beyond 2^53), or null. */
  whole(z: Ball): number | null {
    const n = this.x.whole_number(z.p);
    return Number.isNaN(n) ? null : n;
  }

  // ---- functions
  function(name: string): Fn {
    const fn = Object.prototype.hasOwnProperty.call(this.functions, name) ? this.functions[name] : undefined;
    if (!fn) throw new NotProvable(`mp.${name} has no rigorous counterpart here`);
    const arity = ARITY[name] ?? [1];
    const check = (args: Value[]) => { if (!arity.includes(args.length)) throw failed("a function was called with the wrong number of values"); };
    if (name === "quad" || name === "nsum" || name === "nprod" || name === "findroot") return (...args) => { check(args); return fn(...args); };
    if (name === "gammainc") return (...args) => { check(args); return fn(...args.map((a) => a === Infinity ? a : this.ball(a))); };
    return (...args) => { check(args); return fn(...args.map((a) => this.ball(a))); };
  }

  private table(): Record<string, Fn> {
    const x = this.x, one = (f: string) => (z: Ball) => this.b(x[f](z.p));
    const call = (f: string, ...args: Ball[]) => this.b(x[f](...args.map((a) => a.p)));
    const clear = (z: Ball): boolean => x.off_negative_axis(z.p) !== 0;
    const order = (n: Ball) => this.whole(n) !== null;
    const I = (n: number) => this.int(n);
    const sub = (a: Ball, b: Ball) => this.sub(a, b), add = (a: Ball, b: Ball) => this.add(a, b);
    const mul = (a: Ball, b: Ball) => this.mul(a, b), div = (a: Ball, b: Ball) => this.div(a, b);
    const exp = one("f_exp"), gamma = one("f_gamma"), rgamma = one("f_rgamma");
    const kink = (fn: Fn, name = ""): Fn => (...args) => {              // not analytic anywhere
      if (!this.analytic) return fn(...args);
      if (name && !this.pending) {
        this.pending = new NotProvable(`an integrand that uses mp.${name}, which is not an analytic function, so the error of the integral cannot be bounded here`);
      }
      return this.nan();
    };
    /** refused where analyticity is needed and `ok` is not certain */
    const when = (ok: (...a: Ball[]) => boolean, fn: Fn): Fn => (...args) => this.analytic && !ok(...args) ? this.nan() : fn(...args);
    const never = () => false;
    const real = (z: Ball): Ball => {
      if (!x.imag_zero(z.p)) throw new NotProvable("a real-only function of a value that is not real");
      return z;
    };
    const imaginary = (n: number, d = 1) => {                           // i n / d
      const q = div(I(n), I(d));
      return this.b(x.complex_of(I(0).p, q.p));
    };
    const pi = () => this.b(x.const_pi());
    const kelvin = (which: string): Fn => (n: Ball, z: Ball) => {
      if (this.analytic) return this.nan();
      if (!x.imag_zero(z.p) || !x.imag_zero(n.p)) throw new NotProvable("a Kelvin function of a value that is not real");
      const w = which === "ber" || which === "bei"
        ? call("f_bessel_j", n, mul(z, exp(div(mul(imaginary(3), pi()), I(4)))))
        : mul(exp(div(mul(mul(imaginary(-1), pi()), n), I(2))), call("f_bessel_k", n, mul(z, exp(div(mul(imaginary(1), pi()), I(4))))));
      return this.b(which === "ber" || which === "ker" ? x.real_part(w.p) : x.imag_part(w.p));
    };
    const struve = (sign: number): Fn => (v: Ball, z: Ball) => {
      if (this.analytic && !(order(v) || clear(z))) return this.nan();
      const half3 = div(I(3), I(2));
      const series = call("f_hyp1f2", I(1), half3, add(v, half3), div(mul(mul(I(sign), z), z), I(4)));
      return mul(mul(mul(this.pow(div(z, I(2)), add(v, I(1))), series), rgamma(half3)), rgamma(add(v, half3)));
    };
    const bessel = (f: string, entireForWholeOrder: boolean): Fn =>
      when((n, z) => (entireForWholeOrder && order(n)) || clear(z), (n, z) => call(f, n, z));
    const poly = (f: string): Fn => when((n) => (this.whole(n) ?? -1) >= 0, (n, z) => call(f, n, z));
    const log = (z: Ball): Ball => this.b(this.analytic ? x.f_log_analytic(z.p) : x.f_log(z.p));
    const hankel = (sign: number): Fn => kink((n: Ball, z: Ball) => add(call("f_bessel_j", n, z), mul(imaginary(sign), call("f_bessel_y", n, z))));
    const t: Record<string, Fn> = {
      mpf: (z) => z,
      power: (a, b) => this.pow(a, b),
      log: (z, base) => base === undefined ? log(z) : div(log(z), log(base)),
      log10: (z) => div(log(z), log(I(10))),
      log1p: when((z) => clear(add(z, I(1))), one("f_log1p")),
      sqrt: (z) => this.b(this.analytic ? x.f_sqrt_analytic(z.p) : x.f_sqrt(z.p)),
      cbrt: (z) => { const third = div(I(1), I(3)); return this.b(this.analytic ? x.power_analytic(z.p, third.p) : x.power(z.p, third.p)); },
      root: (z, n) => { const part = div(I(1), n); return this.b(this.analytic ? x.power_analytic(z.p, part.p) : x.power(z.p, part.p)); },
      acosh: when((z) => clear(sub(z, I(1))), one("f_acosh")),
      factorial: (z) => gamma(add(z, I(1))),
      beta: (a, b) => mul(mul(gamma(a), gamma(b)), rgamma(add(a, b))),
      polygamma: when((m) => order(m), (m, z) => call("f_polygamma", m, z)),
      lerchphi: kink((z, s, a) => call("f_lerch_phi", z, s, a)),
      struveh: struve(-1), struvel: struve(1),
      ber: kelvin("ber"), bei: kelvin("bei"), ker: kelvin("ker"), kei: kelvin("kei"),
      ff: when((_a, n) => order(n), (a, n) => mul(gamma(add(a, I(1))), rgamma(add(sub(a, n), I(1))))),
      rf: when((_a, n) => order(n), (a, n) => call("f_rising", a, n)),
      binomial: (n, k) => mul(mul(gamma(add(n, I(1))), rgamma(add(k, I(1)))), rgamma(add(sub(n, k), I(1)))),
      zeta: (s, a) => a === undefined ? this.b(x.f_zeta(s.p)) : this.analytic ? this.nan() : call("f_hurwitz_zeta", s, a),
      polylog: when((_s, z) => clear(sub(I(1), z)), (s, z) => call("f_polylog", s, z)),
      lambertw: (z, k) => {
        const branch = k === undefined ? 0 : this.whole(k);
        if (branch === null || !Number.isFinite(branch)) throw new NotProvable("a branch of the Lambert W function that is not a whole number");
        if (this.analytic && !(branch === 0 && clear(add(z, exp(I(-1)))))) return this.nan();
        return this.b(x.f_lambertw(z.p, branch));
      },
      besselj: bessel("f_bessel_j", true), besseli: bessel("f_bessel_i", true),
      bessely: bessel("f_bessel_y", false), besselk: bessel("f_bessel_k", false),
      hankel1: hankel(1), hankel2: hankel(-1),
      e1: when(clear, (z) => call("f_expint", I(1), z)),
      expint: when((_n, z) => clear(z), (n, z) => call("f_expint", n, z)),
      gammainc: (z, a, b) => {                                            // the integral of t^(z-1) e^(-t) from a to b
        if (this.analytic) return this.nan();
        if (z === Infinity || a === Infinity) throw new NotProvable("infinity inside the arithmetic (only a limit of a sum or an integral may be infinite)");
        if (b === undefined || b === Infinity) return a === undefined ? gamma(z) : call("f_gamma_upper", z, a);
        if (x.real_zero(a.p) && x.imag_zero(a.p)) return call("f_gamma_lower", z, b);
        return sub(call("f_gamma_upper", z, a), call("f_gamma_upper", z, b));
      },
      ellipk: when((m) => clear(sub(I(1), m)), one("f_elliptic_k")),
      ellipe: when(never, (a, m) => m === undefined ? this.b(x.f_elliptic_e(a.p)) : call("f_elliptic_e_inc", a, m)),
      ellipf: kink((phi, m) => call("f_elliptic_f", phi, m)),
      ellippi: when(never, (n, a, m) => m === undefined ? call("f_elliptic_pi", n, a) : call("f_elliptic_pi_inc", n, a, m)),
      agm: kink((a, b) => b === undefined ? this.b(x.f_agm1(a.p)) : call("f_agm", a, b)),
      hyp0f1: (b, z) => call("f_hyp0f1", b, z),
      hyp1f1: (a, b, z) => call("f_hyp1f1", a, b, z),
      hyp2f1: when((_a, _b, _c, z) => clear(sub(I(1), z)), (a, b, c, z) => call("f_hyp2f1", a, b, c, z)),
      hyperu: when((_a, _b, z) => clear(z), (a, b, z) => call("f_hyperu", a, b, z)),
      legendre: when((n) => (this.whole(n) ?? -1) >= 0, (n, z) => call("f_legendre", n, I(0), z)),
      hermite: poly("f_hermite"), chebyt: poly("f_chebyt"), chebyu: poly("f_chebyu"),
      laguerre: when((n) => (this.whole(n) ?? -1) >= 0, (n, a, z) => z === undefined ? call("f_laguerre", n, I(0), a) : call("f_laguerre", n, a, z)),
      re: kink(one("real_part"), "re"), im: kink(one("imag_part"), "im"), fabs: kink(one("absolute"), "fabs"),
      sign: kink((z) => this.b(x.f_sign(real(z).p)), "sign"), floor: kink((z) => this.b(x.f_floor(real(z).p)), "floor"),
      ceil: kink((z) => this.b(x.f_ceil(real(z).p)), "ceil"), atan2: kink((b, a) => call("f_atan2", real(b), real(a)), "atan2"),
      erfinv: kink((z) => this.b(x.f_erfinv(real(z).p))),
      quad: () => { throw new NotProvable(INTEGRAL); },
      nsum: (f, limits) => this.nsum(f, limits, false), nprod: (f, limits) => this.nsum(f, limits, true),
      findroot: (f, start) => this.findroot(f, start),
    };
    for (const [name, f] of Object.entries(PLAIN)) t[name] = one(f);
    for (const [name, [f, ok]] of Object.entries(CUT)) t[name] = when((z) => x[ok](z.p) !== 0, one(f));
    return t;
  }

  private nsum(f: Value, limits: Value, product: boolean): Ball {
    if (typeof f !== "function" || !Array.isArray(limits) || limits.length !== 2) throw new NotProvable("a sum without two limits");
    if (limits.some((p) => p === Infinity || p === -Infinity)) throw new NotProvable("an infinite sum (its tail has no rigorous bound here)");
    const [first, last] = limits.map((p) => this.whole(this.ball(p)));
    if (first === null || last === null) {
      throw new NotProvable("a sum whose limits are not whole numbers (a count given as a number with a fraction: the sum has no value there)");
    }
    if (!(last - first + 1 <= MAX_SUM_TERMS)) throw new NotProvable("a sum of more than two million terms");
    const x = this.x, total = this.int(product ? 1 : 0), here = x.mark();
    for (let n = first; n <= last; n++) {
      const term = this.ball(f(this.int(n)));
      x.exchange(total.p, product ? x.mul(total.p, term.p) : x.add(total.p, term.p));
      x.release(here);                                                // the values made for this term are done with
    }
    return total;
  }

  /**
   * mp.findroot(f, start): a real root of f, proven. Located by the secant method (which proves nothing), then shown to
   * exist and to be the only root in its enclosure: f is analytic on a square around the point (so its derivatives are
   * bounded there by Cauchy's estimates), its derivative on a small interval X is enclosed, and the interval Newton
   * step maps X strictly inside itself. The ball returned is the image of that step.
   */
  private findroot(f: Value, start: Value): Ball {
    const x = this.x;
    if (this.analytic) {
      this.pending ??= new NotProvable("a root search inside an integrand (the root is not shown analytic in the variable of integration here)");
      return this.nan();
    }
    if (Array.isArray(start)) throw new NotProvable("a root search with more than one starting value");
    if (typeof f !== "function") throw new NotProvable("a root search without a function");
    const at = (z: Ball): Ball => this.ball(f(z));
    const isReal = (z: Ball) => x.is_finite(z.p) !== 0 && x.imag_zero(z.p) !== 0;
    const realMid = (z: Ball, what: string): Ball => {
      if (!isReal(z)) throw new NotProvable(`a root search in which ${what} is not a real number`);
      return this.b(x.midpoint(z.p));
    };
    const { add, sub, mul, div } = { add: this.add.bind(this), sub: this.sub.bind(this), mul: this.mul.bind(this), div: this.div.bind(this) };
    const abs = (z: Ball) => this.b(x.absolute(z.p)), upper = (z: Ball) => this.b(x.upper_bound(z.p)), two = (n: number) => this.b(x.two_to(n));
    const less = (a: Ball, b: Ball) => x.real_less(a.p, b.p) !== 0, hasZero = (z: Ball) => x.real_has_zero(z.p) !== 0;
    const zero = this.int(0);
    let a = realMid(this.ball(start), "the starting value");
    let b = add(a, two(-2));
    let fa = realMid(at(a), "the function");
    const small = two(-(this.bits - 6));
    let settled = false;
    for (let step = 0; step < 120; step++) {
      const fb = realMid(at(b), "the function");
      const gap = sub(b, a);
      if (x.real_zero(gap.p)) { settled = true; break; }
      const slope = div(sub(fb, fa), gap);
      if (hasZero(slope)) { settled = true; break; }
      [a, b, fa] = [b, realMid(sub(b, div(fb, slope)), "a step of the search"), fb];
      if (less(abs(sub(b, a)), mul(small, abs(b))) || x.real_zero(sub(b, a).p) || x.real_zero(fb.p)) { settled = true; break; }
    }
    if (!settled) throw new NotProvable("a root search that did not settle");
    const r = b;
    let radius = x.real_zero(r.p) ? two(-3) : div(upper(abs(r)), this.int(8));
    let bound: Ball | null = null;
    this.analytic = true;
    try {
      for (let tries = 0; tries < 48; tries++) {
        const side = upper(radius);
        const got = at(this.b(x.complex_of(x.real_ball(r.p, side.p), x.real_ball(zero.p, side.p))));
        if (this.pending) {
          const why = this.pending.message;
          this.pending = null;
          throw new NotProvable("a root search whose function is not analytic near the root: " + why);
        }
        if (x.is_finite(got.p)) { bound = got; break; }
        radius = div(radius, this.int(16));
      }
    } finally { this.analytic = false; }
    if (!bound) throw new NotProvable("a root search whose function could not be shown analytic near the root");
    const m = upper(abs(bound));
    const fr = at(r);
    if (!isReal(fr)) throw new NotProvable("a root search whose function is not real at the root");
    const h = mul(radius, two(-Math.floor(this.bits / 3)));
    const ends = [at(add(r, h)), at(sub(r, h))];
    if (!ends.every(isReal)) throw new NotProvable("a root search whose function is not real near the root");
    const slope0 = div(sub(ends[0], ends[1]), mul(this.int(2), h));
    const cube = (z: Ball) => this.pow(z, this.int(3)), square = (z: Ball) => this.pow(z, this.int(2));
    const truncation = div(mul(mul(h, h), m), cube(sub(radius, h)));   // the third derivative is at most 6 M / (R - h)^3 there
    const slopeOn = (delta: Ball): Ball => {                           // the derivative on X: the second is at most 2 M / (R - delta)^2
      const spread = add(truncation, div(mul(mul(delta, this.int(2)), m), square(sub(radius, delta))));
      return this.b(x.real_ball(slope0.p, upper(spread).p));
    };
    const first = slopeOn(zero);
    if (hasZero(first)) throw new NotProvable("a root search at a root where the derivative cannot be told from zero (a multiple root)");
    const delta = upper(add(add(mul(this.int(2), upper(abs(div(fr, first)))), mul(mul(upper(abs(r)), small), small)), two(-8 * this.bits)));
    if (!less(delta, div(radius, this.int(4)))) throw new NotProvable("a root search whose root could not be isolated");
    const slope = slopeOn(delta);
    const whole = at(this.b(x.real_ball(r.p, delta.p)));               // f real-valued on the whole of X
    if (hasZero(slope) || !isReal(whole)) throw new NotProvable("a root search whose root could not be isolated");
    const step = div(fr, slope);
    if (!less(upper(abs(step)), delta)) throw new NotProvable("a root search whose root could not be isolated");
    this.rootSearches++;
    return sub(r, step);
  }

  // ---- reading a result
  isReal(v: Ball): boolean { return this.x.imag_has_zero(v.p) !== 0; }
  imagIsZero(v: Ball): boolean { return this.x.imag_zero(v.p) !== 0; }
  imagIsFinite(v: Ball): boolean { return this.x.imag_finite(v.p) !== 0; }
  imagPart(v: Ball): Ball { return this.b(this.x.imag_part(v.p)); }
  realIsFinite(v: Ball): boolean { return this.x.real_finite(v.p) !== 0; }
  realHasZero(v: Ball): boolean { return this.x.real_has_zero(v.p) !== 0; }
  /**
   * The real part to the digits that the ball certifies, rounded by the rule of rounding.ts (a half to the even digit);
   * how many digits there are (null for exactly zero); and whether the last one is the rule's. "settled": every number
   * in the ball rounds to the value shown. "half way": the ball holds the half way point between two decimals of this
   * length and has shrunk to one part in 10^(digits + TIE_DIGITS) around it; the even one is shown. "open": more
   * precision would tell.
   */
  certified(v: Ball, digits = this.digits): [text: string, count: number | null, state: "settled" | "half way" | "open"] {
    const x = this.x;
    if (!x.real_finite(v.p)) return ["", 0, "open"];
    if (x.real_zero(v.p)) return ["0", null, "settled"];
    if (x.real_has_zero(v.p)) return ["", 0, "open"];
    // Arb's own text says how many digits the ball certifies, each within one unit of the last. Which decimal of that
    // length is shown is then the rule's to say.
    const text = readText(x, x.certified(v.p, digits));
    const count = text.split(/[eE]/)[0].replace(/^[+-]+/, "").replace(".", "").replace(/^0+/, "").length;
    if (!count) return [text, count, "open"];
    const [mid, rad, exp] = readText(x, x.decimal_ball(v.p, count + TIE_DIGITS + 10)).split(" ");
    const m = BigInt(mid), r = BigInt(rad), found = between(m - r, m + r, count);
    if (!found) return [text, count, "open"];
    const narrow = r * 10n ** BigInt(count + TIE_DIGITS) <= (m < 0n ? -m : m);
    return [ballLayout(found.m, found.k + Number(exp), digits), count, found.same ? "settled" : narrow ? "half way" : "open"];
  }
  /** Would more precision still tell which way a number that is shown rounds? */
  undecided(value: Ball, computed: Ball[], digits: number): boolean {
    const open = (v: Ball, n: number) => { const [, count, state] = this.certified(v, n); return state === "open" && (count === null || count >= n); };
    return open(value, digits) || (!this.isReal(value) && open(this.imagPart(value), digits)) || computed.some((v) => open(v, Math.min(digits, 30)));
  }
  toText(v: Ball, digits = this.digits): string {
    const [text] = this.certified(v, digits);
    if (this.isReal(v) || !this.x.imag_finite(v.p)) return text;
    return `(${text || "?"} + ${this.certified(this.imagPart(v), digits)[0] || "?"}j)`;
  }
  /** The real part's ball as exact decimal bounds: lower <= true value <= upper. */
  enclosure(v: Ball, digits = this.digits): { lower: string; upper: string; midpoint: string; radius: string } {
    const [mid, rad, exp] = readText(this.x, this.x.decimal_ball(v.p, digits + 4)).split(" ");
    const m = BigInt(mid), r = BigInt(rad), e = Number(exp);
    return { lower: scientific((m - r).toString(), e), upper: scientific((m + r).toString(), e), midpoint: scientific(mid, e), radius: scientific(rad, e) };
  }
  toNumber(v: Ball): number { return this.x.to_double(v.p); }
  /** The value as a float64 when float64 can hold it in full, else null. */
  toFloat(v: Ball): number | null {
    const n = this.x.to_double(v.p);
    return !Number.isFinite(n) || (n === 0 && !this.x.real_zero(v.p)) || (n !== 0 && Math.abs(n) < 2.2250738585072014e-308) ? null : n;
  }
  /**
   * True when the ball certainly does not meet the interval [lower, upper] of real numbers: two proven enclosures of one
   * value always meet, so a gap between them means they enclose different values.
   */
  apart(v: Ball, lower: string, upper: string): boolean {
    if (!this.isReal(v)) return true;
    return this.x.real_less(v.p, this.fromText(lower).p) !== 0 || this.x.real_less(this.fromText(upper).p, v.p) !== 0;
  }
  relDiff(a: Ball, b: Ball): number { return this.x.relative_difference(a.p, b.p); }
}

export const INTEGRAL = "an integral (its proof needs more processor time than this server allows for one request; the Python package proves integrals over a finite range)";

/**
 * Turn a checked tree into a function of a name -> ball environment. Nothing is executed.
 *
 * Every step is made once. A part that depends on no input (mp.zeta(3), a constant factor) is evaluated here, when the
 * form is prepared; a part that occurs twice, or that stands inside a sum or a root search without depending on its
 * variable, is evaluated once per run, before the sum or the search begins. A ball that contains a value contains it
 * wherever the value is used, so this changes the work and nothing else.
 */
export function buildArb(parsed: Parsed, be: ArbBackend, shared?: Workspace): (env: Record<string, Ball>) => Ball {
  type Env = Record<string, Value>;
  // what a part depends on: nothing, the form's inputs, or the variable of a sum or a root search around it
  type Part = { run: (env: Env) => Value; on: "nothing" | "inputs" | "variable"; id: string };
  const space = shared ?? new Workspace(), { ids, constants, kept } = space;
  const idOf = (what: string): string => { let n = ids.get(what); if (n === undefined) ids.set(what, n = ids.size); return String(n); };
  const bound: string[] = [];                                        // variables of the sums and searches around this node
  const before: ((env: Env) => void)[][] = [];                       // for each of those: what to evaluate before it begins

  const part = (what: string, inner: Part[], run: (env: Env) => Value): Part => {
    const id = idOf(what + "(" + inner.map((p) => p.id).join(",") + ")");
    if (inner.some((p) => p.on === "variable")) return { run, on: "variable", id: id + "v" };
    if (inner.every((p) => p.on === "nothing")) {
      if (!constants.has(id)) constants.set(id, run(NOTHING));
      const v = constants.get(id);
      return { run: () => v, on: "nothing", id };
    }
    const once = (env: Env): Value => {
      let v = kept.get(id);
      if (v === undefined) kept.set(id, v = run(env));
      return v;
    };
    if (before.length) before[0].push(once);                          // inside a sum or a search: made before the outermost one begins
    return { run: once, on: "inputs", id };
  };
  const comp = (node: Node): Part => {
    switch (node.t) {
      case "num": { const id = idOf("n" + node.s); if (!constants.has(id)) constants.set(id, be.literal(node)); const v = constants.get(id); return { run: () => v, on: "nothing", id }; }
      case "name": { const name = node.id; return { run: (env) => env[name], on: bound.includes(name) ? "variable" : "inputs", id: idOf("x" + name) }; }
      case "const": { const id = idOf("c" + node.name); if (!constants.has(id)) constants.set(id, be.constant(node.name)); const v = constants.get(id); return { run: () => v, on: "nothing", id }; }
      case "neg": { const z = comp(node.x), f = z.run; return part("neg", [z], (env) => { const v = f(env); return typeof v === "number" ? -v : be.neg(be.ball(v)); }); }
      case "bin": {
        const left = comp(node.l), right = comp(node.r), l = left.run, r = right.run;
        const run: (env: Env) => Value = node.op === "+" ? (env) => be.add(be.ball(l(env)), be.ball(r(env)))
          : node.op === "-" ? (env) => be.sub(be.ball(l(env)), be.ball(r(env)))
            : node.op === "*" ? (env) => be.mul(be.ball(l(env)), be.ball(r(env)))
              : node.op === "/" ? (env) => be.div(be.ball(l(env)), be.ball(r(env)))
                : (env) => be.pow(be.ball(l(env)), be.ball(r(env)));
        return part(node.op, [left, right], run);
      }
      case "call": {
        const fn = be.function(node.fn), parts = node.args.map(comp), runs = parts.map((p) => p.run);
        return part(node.fn, parts, runs.length === 1 ? (env) => fn(runs[0](env)) : (env) => fn(...runs.map((f) => f(env))));
      }
      case "lambda": {
        const names = node.params, first: ((env: Env) => void)[] = [];
        // a name that shadows an input or an outer variable would confuse what a part depends on: such a form is not evaluated here
        if (names.some((n) => bound.includes(n) || parsed.args.includes(n))) throw new NotProvable("a sum or a root search whose variable has the name of another value");
        bound.push(...names);
        before.push(first);
        const body = comp(node.body);
        before.pop();
        bound.length -= names.length;
        const run = (env: Env) => {
          for (const make of first) make(env);
          return (...values: Value[]) => {
            if (values.length !== names.length) throw failed("a lambda in the pure form was called with the wrong number of values");
            const inner: Env = { ...env };
            for (let i = 0; i < names.length; i++) inner[names[i]] = values[i];
            return body.run(inner);
          };
        };
        // the same body with another variable's name is another part; a lambda is never kept, only what is inside it
        const id = idOf("lambda " + names.join(",") + ":" + body.id);
        return { run, on: bound.length ? "variable" : "inputs", id };
      }
      case "list": { const items = node.items.map(comp), runs = items.map((p) => p.run); return part("list", items, (env) => runs.map((f) => f(env))); }
    }
  };
  const body = comp(parsed.body), names = parsed.args;
  return (values) => {
    const env: Env = Object.create(null);
    for (const n of names) {
      if (!(values[n] instanceof Ball)) throw invalid("missing values for: " + names.filter((k) => !(values[k] instanceof Ball)).join(", "));
      env[n] = values[n];
    }
    if (!shared) space.begin();
    const out = body.run(env);
    if (!(out instanceof Ball)) throw new NotProvable("the form did not produce a number");
    return out;
  };
}
const NOTHING: Record<string, Value> = Object.freeze(Object.create(null));

/**
 * What the forms of one record have evaluated, so that a part that stands in two of them is evaluated once. For one
 * working precision. `begin` before each new set of input values, and whenever a value in it changes.
 */
export class Workspace {
  readonly ids = new Map<string, number>();
  readonly constants = new Map<string, Value>();
  readonly kept = new Map<string, Value>();
  begin(): void { this.kept.clear(); }
}

export interface ProverOptions {
  /** Work one request may spend on a proof, in units of fuel (one unit: one function of the library entered). Default: no practical limit. */
  fuel?: number;
  /** Most working precision, in bits. Default 8192, or 32 times the first precision when that is more. */
  maxBits?: number;
}

/**
 * The proving calculator: hand it the compiled engine (stoodfast-arb.wasm as a WebAssembly.Module) and pass it to the
 * library as `prover`. Without one, the library computes and says so.
 */
export class Prover {
  readonly engine: Engine;
  fuel: number;
  maxBits: number | undefined;
  /** Fuel the last session spent (for measuring). */
  lastSpent = 0;
  constructor(module: WebAssembly.Module, options: ProverOptions = {}) {
    this.engine = new Engine(module);
    this.fuel = options.fuel ?? 2_000_000_000;
    this.maxBits = options.maxBits;
  }
  /** The engine's name as results show it. */
  get name(): string { return `Arb ball arithmetic (FLINT ${this.engine.version}, WebAssembly)`; }

  /**
   * Run `work` with a fresh allowance of fuel. `work` gets a function that raises the precision until a form's value is
   * pinned down to the digits asked for, and one that says how much fuel is left.
   */
  session<T>(work: (tools: ProverSession) => T): T {
    const x = this.engine.open(this.fuel);
    try {
      return work(new ProverSession(x, this.fuel, this.maxBits));
    } catch (e) {
      this.engine.settle(e);
      if (e instanceof OutOfFuel) throw new NotProvable(OUT_OF_WORK, true);
      if (e instanceof NotProvable || e instanceof StoodfastError) throw e;
      if (e instanceof RangeError) throw new NotProvable("the expression is nested too deeply to evaluate");
      throw new NotProvable("a step the arithmetic library could not carry out");
    } finally {
      this.lastSpent = Math.min(2_000_000_000, Math.floor(this.fuel)) - Math.max(0, x.get_fuel());
    }
  }

  /** Run a few forms once, so that the code they use is compiled and the constants are at hand before the first request. */
  warmUp(parse: (source: string) => Parsed): void {
    const allowed = this.fuel;
    this.fuel = 2_000_000_000;
    try {
      for (const [source, at] of WARM_UP) {
        const form = parse(source);
        for (let round = 0; round < 2; round++) {
          this.session((s) => {
            const run = (be: ArbBackend) => ({ value: buildArb(form, be)(Object.fromEntries(Object.entries(at).map(([n, v]) => [n, be.fromText(v)]))) });
            const [be, got] = s.prove(run, 30);
            be.toText(got.value); be.enclosure(got.value); be.toFloat(got.value); be.relDiff(got.value, be.fromText("1.5"));
          });
        }
      }
      this.engine.remember();
    } finally { this.fuel = allowed; }
  }
}

/** Every kind of function the library's forms use, at ordinary points: elementary functions, the special functions, a sum, a root. */
const WARM_UP: [string, Record<string, string>][] = [
  ["def f(x, y):\n    return mp.exp(mp.mpf(-1) * x) * mp.power(x, y) / (mp.mpf(1) + mp.exp(x * y)) + mp.log(x) * mp.sqrt(y) - mp.power(x, mp.mpf(3)) * mp.sin(y) * mp.cos(x) + mp.sinh(x) / mp.cosh(y) + mp.tanh(x * y) + mp.atan(x) * mp.asin(y) * mp.acos(y) * mp.tan(y) * mp.atanh(y) * mp.asinh(x) * mp.acosh(x) + 2.5 * mp.pi * mp.e * mp.euler\n", { x: "1.37e1", y: "0.31" }],
  ["def f(x, y):\n    return mp.gamma(x) * mp.loggamma(x) + mp.zeta(mp.mpf(3)) * mp.zeta(mp.mpf(5)) * mp.zeta(mp.mpf(7)) * mp.zeta(mp.mpf(9)) * mp.zeta(mp.mpf(11)) * mp.zeta(mp.mpf(5) / 2) + mp.lambertw(x) + mp.erf(y) * mp.erfc(x)\n", { x: "5.37", y: "0.31" }],
  ["def f(x, y):\n    return mp.polylog(mp.mpf(5) / 2, -x) + mp.polylog(mp.mpf(1) / 2, -mp.exp(y)) + mp.polylog(mp.mpf(3) / 2, mp.exp(-x))\n", { x: "5.37", y: "20.5" }],
  ["def f(x, y):\n    return mp.besselj(0, x) * mp.besselj(1, y) * mp.bessely(0, x) + mp.besseli(0, x) * mp.besseli(1, y) + mp.besselk(0, x) * mp.besselk(1, y) * mp.besselk(1, x)\n", { x: "5.37", y: "20.5" }],
  ["def f(x, y):\n    return mp.nsum(lambda n: mp.exp(-n * x) / n, [mp.mpf(1), mp.mpf(5)]) + mp.findroot(lambda t: mp.cos(t) - t * x, y)\n", { x: "1.37", y: "0.31" }],
];

export class ProverSession {
  readonly x: Exports;
  private readonly allowed: number;
  private readonly maxBits: number | undefined;
  constructor(x: Exports, allowed: number, maxBits: number | undefined) { this.x = x; this.allowed = allowed; this.maxBits = maxBits; }
  /** Units of fuel spent so far in this session. */
  spent(): number { return Math.min(2_000_000_000, Math.floor(this.allowed)) - this.x.get_fuel(); }
  left(): number { return this.x.get_fuel(); }
  /** Do something that may spend at most `most` units of what is left. Running out ends the session's use of the engine. */
  within<T>(most: number, work: () => T): T {
    const left = this.x.get_fuel(), held = Math.max(0, left - Math.floor(most));
    this.x.set_fuel(left - held);
    try { return work(); } finally { this.x.set_fuel(this.x.get_fuel() + held); }
  }

  /**
   * Evaluate with rising precision until the ball certifies `digits` digits. Stops early when the work left is less than
   * the last precision took: the next one takes at least as much. `from` is the least precision to begin with, in bits.
   * A value that is to be `shown` goes on until the last digit is settled by the rounding rule (rounding.ts), for the
   * inputs computed on the way too.
   */
  prove<T extends { value: Ball; computed?: Record<string, Ball> }>(run: (be: ArbBackend) => T, digits: number, from = 0, shown = true): [ArbBackend, T] {
    try { return this.raise(run, digits, from, shown); } catch (e) {     // running out while the result is read counts as well
      if (e instanceof OutOfFuel) throw new NotProvable(OUT_OF_WORK, true);
      throw e;
    }
  }
  private raise<T extends { value: Ball; computed?: Record<string, Ball> }>(run: (be: ArbBackend) => T, digits: number, from: number, shown: boolean): [ArbBackend, T] {
    let bits = Math.max(from, Math.floor(digits * 3.33) + 48), undefinedRuns = 0;
    const ceiling = this.maxBits ?? Math.max(8192, bits * 32);
    for (;;) {
      const before = this.x.get_fuel();
      const be = new ArbBackend(this.x, digits, bits);
      let got: T;
      try { got = run(be); } catch (e) {
        if (e instanceof StoodfastError && e.code !== "invalid_input") throw new NotProvable(e.message);
        throw e;
      }
      const [, count] = be.certified(got.value, digits);
      if (count === null || count >= digits) {
        if (!be.imagIsFinite(got.value)) throw new NotProvable("the imaginary part could not be enclosed");
        if (!shown || !be.undecided(got.value, Object.values(got.computed ?? {}), digits)) return [be, got];
        if (bits >= ceiling) throw new NotProvable(`at ${bits} bits of working precision the last of ${digits} digits is not settled`);
        if (this.x.get_fuel() < before - this.x.get_fuel()) throw new NotProvable(OUT_OF_WORK, true);
        bits = Math.min(ceiling, bits * 2);
        continue;
      }
      const finite = be.realIsFinite(got.value);
      undefinedRuns = finite ? 0 : undefinedRuns + 1;
      if (undefinedRuns >= 3) {
        throw new NotProvable("the enclosure is not finite however high the working precision: the form is not defined at these inputs, or a step divides by something that cannot be told from zero");
      }
      if (bits >= ceiling) {
        const why = !finite ? "the enclosure is not finite" : be.realHasZero(got.value) ? "it cannot be told from zero" : `it pins down ${count} digits`;
        throw new NotProvable(`at ${bits} bits of working precision the enclosure is still too wide for ${digits} digits (${why})`);
      }
      const left = this.x.get_fuel();
      if (left < before - left) throw new NotProvable(OUT_OF_WORK, true);
      bits = Math.min(ceiling, bits * 2);
    }
  }
}

