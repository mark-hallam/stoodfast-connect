/**
 * A strict whitelist evaluator for the Python pure forms in Stoodfast records, in float64.
 *
 * A record's Python form is text from the network. It is never executed: there is no
 * eval, no Function constructor and no dynamic import in this package. The text is
 * tokenised and parsed by the small parser below into a tree, and the tree is interpreted.
 *
 * Accepted, and nothing else:
 *
 *     def f(<plain argument names>):
 *         return <expression>
 *
 * where an expression is built from numbers; the function's argument names; lambda
 * parameters; `mp.<name>` for a whitelisted constant or function; calls of whitelisted
 * `mp` functions with positional arguments; + - * / **; unary + and -; `lambda` with
 * plain parameters as the first argument of quad, findroot or nsum; and list literals
 * of expressions (integration limits).
 *
 * Precision is float64 (about 15 digits). Special functions that need arbitrary
 * precision (polylog, zeta, Bessel, ...) are not provided: such forms are answered
 * with `needs_mpmath`, pointing to the Python package. Every result is checked against
 * the record's own test values by the caller (actions.ts); a form this evaluator cannot
 * reproduce to nine digits is refused rather than answered.
 */
import { invalid, refused, StoodfastError } from "./spec.ts";

export const MAX_SOURCE_CHARS = 100_000;
export const MAX_NODES = 60_000;
const MAX_DEPTH = 200;
const MAX_LAMBDA_DEPTH = 6;
const NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;
export const NUMBER_RE = /^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,5})?$/;

export type Node =
  | { t: "num"; v: number; s: string }                               // s: the number as written in the form
  | { t: "name"; id: string }
  | { t: "const"; name: string }
  | { t: "call"; fn: string; args: Node[] }
  | { t: "bin"; op: "+" | "-" | "*" | "/" | "**"; l: Node; r: Node }
  | { t: "neg"; x: Node }
  | { t: "lambda"; params: string[]; body: Node }
  | { t: "list"; items: Node[] };

export interface Parsed {
  name: string;
  args: string[];
  body: Node;
  mpNames: Set<string>;
}

const unsafe = (why: string, at?: number) =>
  refused(`pure form refused: ${why}${at === undefined ? "" : ` (character ${at})`}`,
    "only arithmetic and whitelisted functions are evaluated; nothing in a record is ever executed");

// ---------------------------------------------------------------- tokens

interface Token { k: "name" | "num" | "op" | "end"; v: string; at: number }
const OPS = ["**", "(", ")", "[", "]", ",", ":", ".", "+", "-", "*", "/"];

function tokenise(source: string): Token[] {
  const out: Token[] = [];
  let i = 0;
  const n = source.length;
  while (i < n) {
    const ch = source[i];
    if (ch === " " || ch === "\t" || ch === "\n" || ch === "\r") { i++; continue; }
    if (/[A-Za-z_]/.test(ch)) {
      let j = i + 1;
      while (j < n && /[A-Za-z0-9_]/.test(source[j])) j++;
      out.push({ k: "name", v: source.slice(i, j), at: i });
      i = j;
      continue;
    }
    if (/[0-9]/.test(ch) || (ch === "." && /[0-9]/.test(source[i + 1] ?? ""))) {
      const m = /^(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?/.exec(source.slice(i, i + 800));
      if (!m) throw unsafe("a malformed number", i);
      const after = source[i + m[0].length] ?? "";
      if (/[A-Za-z_0-9]/.test(after)) throw unsafe("a malformed number", i);       // 1j, 0x10, 1_000, ...
      if (m[0].length > 420) throw unsafe("a number literal is too long", i);
      out.push({ k: "num", v: m[0], at: i });
      i += m[0].length;
      continue;
    }
    const op = OPS.find((o) => source.startsWith(o, i));
    if (!op) throw unsafe(`character ${JSON.stringify(ch)} is not allowed`, i);
    if (op === "*" && source.startsWith("**", i)) { out.push({ k: "op", v: "**", at: i }); i += 2; continue; }
    if (op === "/" && source[i + 1] === "/") throw unsafe("operator // is not allowed", i);
    out.push({ k: "op", v: op, at: i });
    i += op.length;
  }
  out.push({ k: "end", v: "", at: n });
  return out;
}

// ---------------------------------------------------------------- whitelist

export const CONSTANT_NAMES = new Set(["pi", "euler", "inf", "e"]);
/** Functions this float64 evaluator provides. */
export const FLOAT_FUNCTIONS = new Set([
  "mpf", "power", "exp", "log", "sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh", "asinh", "acosh",
  "atanh", "sqrt", "cbrt", "fabs", "re", "erf", "erfc", "gamma", "loggamma", "lambertw", "expm1", "log1p", "log10",
  "atan2", "floor", "ceil", "sign", "quad", "findroot", "nsum",
]);
/** Functions the library's forms may use that need the arbitrary-precision evaluator (the Python package). */
export const MPMATH_ONLY = new Set([
  "polylog", "zeta", "besselj", "bessely", "besseli", "besselk", "im", "sec", "csc", "cot", "sech", "csch", "coth",
  "sinc", "ellipk", "ellipe", "ellipf", "ellippi", "agm", "hyp1f1", "hyp2f1", "hyp0f1", "hyperu", "struveh", "struvel",
  "airyai", "airybi", "digamma", "beta", "erfi", "erfinv", "ei", "e1", "expint", "gammainc", "legendre", "hermite",
  "laguerre", "chebyt", "chebyu", "dawson", "fresnels", "fresnelc", "si", "ci", "hankel1", "hankel2", "kei", "ker",
  "bei", "ber", "polygamma", "altzeta", "lerchphi", "jtheta", "factorial", "binomial", "rf", "ff", "nprod",
  "besseljzero", "besselyzero", "airyaizero", "airybizero", "spherharm", "root", "cospi", "sinpi",
]);
const HIGHER_ORDER = new Set(["quad", "findroot", "nsum", "nprod"]);

// ---------------------------------------------------------------- parser

/** Parse and check one pure form. Throws `refused` for anything outside the whitelist. */
export function parse(source: unknown): Parsed {
  if (typeof source !== "string") throw unsafe("not text");
  if (source.length > MAX_SOURCE_CHARS) throw unsafe(`longer than ${MAX_SOURCE_CHARS} characters`);
  if (source.includes("\u0000")) throw unsafe("contains a NUL character");
  const toks = tokenise(source);
  let pos = 0;
  let nodes = 0;
  const mpNames = new Set<string>();
  const peek = () => toks[pos];
  const isOp = (v: string) => toks[pos].k === "op" && toks[pos].v === v;
  const isName = (v: string) => toks[pos].k === "name" && toks[pos].v === v;
  const eat = (v: string) => {
    if (!isOp(v)) throw unsafe(`expected ${JSON.stringify(v)}`, toks[pos].at);
    pos++;
  };
  const count = (at: number) => {
    if (++nodes > MAX_NODES) throw unsafe(`more than ${MAX_NODES} syntax nodes`, at);
  };
  const paramName = (scopeOk: (s: string) => boolean): string => {
    const t = peek();
    if (t.k !== "name" || !NAME_RE.test(t.v) || t.v.startsWith("__") || t.v === "mp" || KEYWORDS.has(t.v) || !scopeOk(t.v)) {
      throw unsafe(`parameter name ${JSON.stringify(t.v.slice(0, 40))} is not allowed`, t.at);
    }
    pos++;
    return t.v;
  };
  const params = (close: string): string[] => {
    const names: string[] = [];
    while (!isOp(close)) {
      if (names.length) eat(",");
      names.push(paramName((s) => !names.includes(s)));
      if (names.length > 64) throw unsafe("too many parameters", peek().at);
    }
    return names;
  };

  function expr(scope: Set<string>, depth: number, lambdaDepth: number): Node {
    if (depth > MAX_DEPTH) throw unsafe("nested too deeply", peek().at);
    let left = term(scope, depth + 1, lambdaDepth);
    while (isOp("+") || isOp("-")) {
      const op = toks[pos++].v as "+" | "-";
      count(peek().at);
      left = { t: "bin", op, l: left, r: term(scope, depth + 1, lambdaDepth) };
    }
    return left;
  }
  function term(scope: Set<string>, depth: number, lambdaDepth: number): Node {
    let left = unary(scope, depth + 1, lambdaDepth);
    while (isOp("*") || isOp("/")) {
      const op = toks[pos++].v as "*" | "/";
      count(peek().at);
      left = { t: "bin", op, l: left, r: unary(scope, depth + 1, lambdaDepth) };
    }
    return left;
  }
  function unary(scope: Set<string>, depth: number, lambdaDepth: number): Node {
    if (depth > MAX_DEPTH) throw unsafe("nested too deeply", peek().at);
    if (isOp("-")) { pos++; count(peek().at); return { t: "neg", x: unary(scope, depth + 1, lambdaDepth) }; }
    if (isOp("+")) { pos++; return unary(scope, depth + 1, lambdaDepth); }
    const base = atom(scope, depth + 1, lambdaDepth);
    if (isOp("**")) {
      pos++;
      count(peek().at);
      return { t: "bin", op: "**", l: base, r: unary(scope, depth + 1, lambdaDepth) };   // right-associative, binds tighter than unary minus on its left
    }
    return base;
  }
  function atom(scope: Set<string>, depth: number, lambdaDepth: number): Node {
    const t = peek();
    count(t.at);
    if (t.k === "num") {
      pos++;
      const v = Number(t.v);
      if (!Number.isFinite(v)) throw unsafe("a non-finite number literal is not allowed", t.at);
      return { t: "num", v, s: t.v };
    }
    if (isOp("(")) {
      pos++;
      const inner = expr(scope, depth + 1, lambdaDepth);
      eat(")");
      return inner;
    }
    if (t.k === "name") {
      if (t.v === "mp" && !scope.has("mp")) {
        pos++;
        eat(".");
        const nameTok = peek();
        if (nameTok.k !== "name") throw unsafe("expected a name after 'mp.'", nameTok.at);
        pos++;
        const name = nameTok.v;
        if (isOp("(")) {
          if (!FLOAT_FUNCTIONS.has(name) && !MPMATH_ONLY.has(name)) throw unsafe(`mp.${name.slice(0, 40)} is not a whitelisted function`, nameTok.at);
          pos++;
          const args: Node[] = [];
          while (!isOp(")")) {
            if (args.length) eat(",");
            if (args.length >= 8) throw unsafe("too many arguments", peek().at);
            args.push(argument(scope, depth + 1, lambdaDepth, name, args.length));
          }
          eat(")");
          if (isOp("(") || isOp(".") || isOp("[")) throw unsafe("only mp.<function>(...) calls are allowed", peek().at);
          mpNames.add(name);
          return { t: "call", fn: name, args };
        }
        if (!CONSTANT_NAMES.has(name)) {
          throw unsafe(`mp.${name.slice(0, 40)} is not a whitelisted constant` + (FLOAT_FUNCTIONS.has(name) || MPMATH_ONLY.has(name) ? " (functions must be called)" : ""), nameTok.at);
        }
        if (isOp(".") || isOp("[")) throw unsafe("attribute access is allowed on 'mp' only", peek().at);
        mpNames.add(name);
        return { t: "const", name };
      }
      if (KEYWORDS.has(t.v)) throw unsafe(`${JSON.stringify(t.v)} is not allowed here`, t.at);
      if (!scope.has(t.v)) throw unsafe(`name ${JSON.stringify(t.v.slice(0, 40))} is not an argument of the formula`, t.at);
      pos++;
      if (isOp("(") || isOp(".") || isOp("[")) throw unsafe("calls, attributes and subscripts are allowed on 'mp' only", peek().at);
      return { t: "name", id: t.v };
    }
    throw unsafe(`unexpected ${JSON.stringify(t.v || "end of text")}`, t.at);
  }
  function argument(scope: Set<string>, depth: number, lambdaDepth: number, fn: string, index: number): Node {
    if (isName("lambda")) {
      const at = peek().at;
      if (!(HIGHER_ORDER.has(fn) && index === 0)) throw unsafe("a lambda is allowed only as the first argument of quad, findroot, nsum or nprod", at);
      if (lambdaDepth >= MAX_LAMBDA_DEPTH) throw unsafe("lambdas nested too deeply", at);
      pos++;
      const names = params(":");
      eat(":");
      if (!names.length || names.length > 3) throw unsafe("a lambda takes one to three parameters", at);
      count(at);
      const inner = new Set(scope);
      for (const p of names) inner.add(p);
      return { t: "lambda", params: names, body: expr(inner, depth + 1, lambdaDepth + 1) };
    }
    if (isOp("[")) {
      const at = peek().at;
      pos++;
      const items: Node[] = [];
      while (!isOp("]")) {
        if (items.length) eat(",");
        if (isOp("[") || isName("lambda")) throw unsafe("only numbers and expressions are allowed in a list", peek().at);
        if (items.length >= 64) throw unsafe("list too long", at);
        items.push(expr(scope, depth + 1, lambdaDepth));
      }
      eat("]");
      count(at);
      return { t: "list", items };
    }
    return expr(scope, depth, lambdaDepth);
  }

  // def f(args): return expr
  if (!isName("def")) throw unsafe("expected exactly one function definition and nothing else", peek().at);
  pos++;
  const nameTok = peek();
  if (nameTok.k !== "name" || KEYWORDS.has(nameTok.v)) throw unsafe("expected a function name", nameTok.at);
  pos++;
  eat("(");
  const args = params(")");
  eat(")");
  eat(":");
  if (!isName("return")) throw unsafe("the function body must be a single return of an expression", peek().at);
  pos++;
  let body: Node;
  try {
    body = expr(new Set(args), 0, 0);
  } catch (e) {
    if (e instanceof RangeError) throw unsafe("nested too deeply");
    throw e;
  }
  if (peek().k !== "end") throw unsafe(`unexpected ${JSON.stringify(peek().v)} after the expression`, peek().at);
  return { name: nameTok.v, args, body, mpNames };
}

const KEYWORDS = new Set(["def", "return", "lambda", "import", "from", "as", "if", "else", "elif", "for", "while", "in",
  "is", "not", "and", "or", "None", "True", "False", "class", "with", "try", "except", "finally", "raise", "yield",
  "await", "async", "global", "nonlocal", "del", "pass", "break", "continue", "assert", "match", "case"]);

// ---------------------------------------------------------------- numerics

/**
 * Stops a runaway evaluation two ways: by the clock, and by a count of steps (one step is one call
 * of a function in the formula). The count matters on hosts where the clock does not advance while
 * code runs (Cloudflare Workers): there it is the only brake, and it keeps a request inside a fixed
 * processor-time budget instead of letting the host cut it off.
 */
export class Deadline {
  private at: number;
  private maxSteps: number;
  steps = 0;
  constructor(ms: number, maxSteps = Infinity) {
    this.at = Date.now() + ms;
    this.maxSteps = maxSteps;
  }
  check(): void {
    const n = ++this.steps;
    if (n > this.maxSteps) {
      throw new StoodfastError("timeout", "this formula needs more computing than this server allows for one request, so it was stopped",
        "use the Python package (pip install 'stoodfast[mpmath]'; stoodfast eval <id> name=value), which has no such limit");
    }
    if ((n & 255) === 0 && Date.now() > this.at) {
      throw new StoodfastError("timeout", "the evaluation ran out of time and was stopped",
        "use the Python package (pip install 'stoodfast[mpmath]') for heavy formulas");
    }
  }
  expired(): boolean { return Date.now() > this.at || this.steps > this.maxSteps; }
}

const failed = (why: string) => new StoodfastError("evaluation_failed", `the formula cannot be evaluated at these inputs (${why})`,
  "check the inputs against the record's stated ranges");
const needsMp = (name: string) => new StoodfastError("needs_mpmath",
  `this formula uses mp.${name}, which the float64 evaluator does not provide`,
  "use the Python package: pip install 'stoodfast[mpmath]', then stoodfast eval <id> name=value");

const LANCZOS = [0.99999999999980993, 676.5203681218851, -1259.1392167224028, 771.32342877765313, -176.61502916214059,
  12.507343278686905, -0.13857109526572012, 9.9843695780195716e-6, 1.5056327351493116e-7];

export function gamma(x: number): number {
  if (x < 0.5) return Math.PI / (Math.sin(Math.PI * x) * gamma(1 - x));
  if (x > 171.7) return Infinity;
  const z = x - 1;
  let a = LANCZOS[0];
  const t = z + 7.5;
  for (let i = 1; i < 9; i++) a += LANCZOS[i] / (z + i);
  return Math.sqrt(2 * Math.PI) * Math.pow(t, z + 0.5) * Math.exp(-t) * a;
}

export function loggamma(x: number): number {
  if (!(x > 0)) throw failed("loggamma of a non-positive number");
  if (x < 0.5) return Math.log(Math.PI / Math.sin(Math.PI * x)) - loggamma(1 - x);
  const z = x - 1;
  let a = LANCZOS[0];
  const t = z + 7.5;
  for (let i = 1; i < 9; i++) a += LANCZOS[i] / (z + i);
  return 0.5 * Math.log(2 * Math.PI) + (z + 0.5) * Math.log(t) - t + Math.log(a);
}

/** erfc by series for small |x| and a continued fraction for large |x| (relative accuracy about 1e-15). */
export function erfc(x: number): number {
  if (Number.isNaN(x)) return NaN;
  if (x < 0) return 2 - erfc(-x);
  if (x < 2.5) return 1 - erfSeries(x);
  if (x > 27) return 0;
  // Lentz's algorithm for the continued fraction of erfc
  const tiny = 1e-300;
  let f = tiny, c = f, d = 0;
  for (let k = 0; k < 500; k++) {
    const a = k === 0 ? 1 : k / 2;
    const b = x;
    d = b + a * d; if (d === 0) d = tiny;
    c = b + a / c; if (c === 0) c = tiny;
    d = 1 / d;
    const delta = c * d;
    f *= delta;
    if (Math.abs(delta - 1) < 1e-16) break;
  }
  return Math.exp(-x * x) / Math.sqrt(Math.PI) * f;
}

function erfSeries(x: number): number {
  let sum = x, term = x;
  for (let n = 1; n < 200; n++) {
    term *= -x * x / n;
    const add = term / (2 * n + 1);
    sum += add;
    if (Math.abs(add) < 1e-17 * Math.abs(sum)) break;
  }
  return 2 / Math.sqrt(Math.PI) * sum;
}

export function erf(x: number): number {
  return Math.abs(x) < 2.5 ? erfSeries(x) : 1 - erfc(x);
}

/** Principal branch of the Lambert W function for real x >= -1/e. */
export function lambertw(x: number): number {
  if (Number.isNaN(x) || x < -1 / Math.E - 1e-15) throw failed("lambertw of a number below -1/e");
  if (x === 0) return 0;
  if (x === Infinity) return Infinity;
  let w: number;
  if (x < -0.25) {
    const p = Math.sqrt(Math.max(0, 2 * (Math.E * x + 1)));
    w = -1 + p - p * p / 3 + 11 * p * p * p / 72;
  } else if (x < 3) {
    w = Math.log1p(x) * (1 - Math.log1p(Math.log1p(x)) / (2 + Math.log1p(x)));
  } else {
    const l1 = Math.log(x), l2 = Math.log(l1);
    w = l1 - l2 + l2 / l1;
  }
  for (let i = 0; i < 60; i++) {
    const ew = Math.exp(w);
    const f = w * ew - x;
    if (f === 0) break;
    const step = f / (ew * (w + 1) - (w + 2) * f / (2 * w + 2));
    w -= step;
    if (Math.abs(step) <= 2e-16 * Math.max(1, Math.abs(w))) break;
  }
  return w;
}

// tanh-sinh (double exponential) quadrature: handles end-point singularities and, through the
// usual substitutions, infinite ranges. Levels are doubled until two agree.
function tanhSinh(f: (x: number) => number, a: number, b: number, deadline: Deadline, guard?: RangeGuard): number {
  const half = (b - a) / 2;
  const at = (t: number): number => {
    const u = Math.PI / 2 * Math.sinh(t);
    const ch = Math.cosh(u);
    const weight = Math.PI / 2 * Math.cosh(t) / (ch * ch);
    if (weight === 0 || !Number.isFinite(weight)) return 0;
    // 1 - |tanh u| without cancellation, so points next to an end stay distinct from it
    const gap = Math.exp(-Math.abs(u)) / ch;
    const x = u >= 0 ? b - half * gap : a + half * gap;
    if (!(x > a && x < b)) return 0;
    const v = f(x);
    return Number.isFinite(v) ? weight * v : 0;
  };
  let h = 1;
  let sum = at(0);
  for (let k = 1; k <= 8; k++) sum += at(k * h) + at(-k * h);
  let previous = sum * h * half;
  for (let level = 1; level <= 12; level++) {
    h /= 2;
    const limit = Math.ceil(7.5 / h);
    for (let k = 1; k <= limit; k += 2) {
      deadline.check();
      sum += at(k * h) + at(-k * h);
    }
    const current = sum * h * half;
    const change = Math.abs(current - previous) / Math.max(1e-300, Math.abs(current));
    if (level >= 3 && change <= 1e-14) return current;
    if (level === 12 && guard) guard.unsettled = Math.max(guard.unsettled, change);     // the best there is, and how far from settled
    previous = current;
  }
  return previous;
}

export function quad(f: (x: number) => number, limits: number[], deadline: Deadline, guard?: RangeGuard): number {
  if (!Array.isArray(limits) || limits.length < 2) throw failed("quad needs a list of limits");
  let total = 0;
  for (let i = 0; i + 1 < limits.length; i++) {
    const a = limits[i], b = limits[i + 1];
    if (Number.isNaN(a) || Number.isNaN(b)) throw failed("an integration limit is not a number");
    if (a === b) continue;
    if (a > b) { total -= quad(f, [b, a], deadline, guard); continue; }
    if (a === -Infinity && b === Infinity) {
      total += tanhSinh((t) => { const d = 1 - t * t; return f(t / d) * (1 + t * t) / (d * d); }, -1, 1, deadline, guard);
    } else if (b === Infinity) {
      // split at a + 1 so a peak near the lower limit and a slow tail are both resolved
      total += tanhSinh(f, a, a + 1, deadline, guard);
      total += tanhSinh((t) => f(a + 1 + t / (1 - t)) / ((1 - t) * (1 - t)), 0, 1, deadline, guard);
    } else if (a === -Infinity) {
      total += tanhSinh((t) => f(b - 1 - t / (1 - t)) / ((1 - t) * (1 - t)), 0, 1, deadline, guard);
      total += tanhSinh(f, b - 1, b, deadline, guard);
    } else {
      total += tanhSinh(f, a, b, deadline, guard);
    }
  }
  return total;
}

/** Secant iteration from x0 (as mpmath's default solver does). */
export function findroot(f: (x: number) => number, x0: number, deadline: Deadline): number {
  if (Array.isArray(x0)) x0 = x0[0];
  let a = x0, b = x0 + 0.25;
  let fa = f(a), fb = f(b);
  for (let i = 0; i < 200; i++) {
    deadline.check();
    if (fb === 0) return b;
    if (!Number.isFinite(fa) || !Number.isFinite(fb)) throw failed("the root function is not finite near its starting point");
    if (fb === fa) throw failed("the root search stalled");
    const c = b - fb * (b - a) / (fb - fa);
    if (!Number.isFinite(c)) throw failed("the root search diverged");
    if (Math.abs(c - b) <= 4e-16 * Math.max(1e-300, Math.abs(c))) return c;
    a = b; fa = fb; b = c; fb = f(b);
  }
  if (Math.abs(fb) < 1e-12) return b;
  throw failed("the root search did not converge");
}

/** Direct summation with Kahan compensation; stops when the terms no longer change the sum. */
export function nsum(f: (n: number) => number, limits: number[], deadline: Deadline): number {
  if (!Array.isArray(limits) || limits.length !== 2) throw failed("nsum needs [first, last]");
  const [first, last] = limits;
  if (!Number.isInteger(first)) throw failed("nsum must start at an integer");
  let sum = 0, comp = 0, quiet = 0;
  const end = last === Infinity ? first + 5_000_000 : last;
  for (let n = first; n <= end; n++) {
    deadline.check();
    const term = f(n);
    if (!Number.isFinite(term)) throw failed("a term of the sum is not finite");
    const y = term - comp, t = sum + y;
    comp = (t - sum) - y;
    sum = t;
    if (last === Infinity) {
      quiet = Math.abs(term) <= 1e-17 * Math.abs(sum) || term === 0 ? quiet + 1 : 0;
      if (quiet >= 8 && n - first >= 8) return sum;
    }
  }
  if (last === Infinity) throw failed("the sum converges too slowly for float64 summation");
  return sum;
}

type Fn = (...args: any[]) => number;

/** The smallest positive float64 that still carries full precision (2^-1022). Below it digits are lost; below 5e-324 there is only zero. */
export const MIN_NORMAL = 2.2250738585072014e-308;

/**
 * What float64 arithmetic did on the way to a result, and a way to find out how many of the result's
 * digits mean anything, so that a number that is not meaningful is never passed off as one.
 *
 *   underflow  an operation on non-zero values gave zero, or a value too small to carry full precision.
 *
 *   jitter     0 for an ordinary run. 1, 2 or 3 for a stability run: every operation's result is nudged by
 *              one to three units in its last place, up or down (a fixed pseudo-random pattern per run),
 *              and every value that is not a whole number (inputs, constants, written numbers) likewise,
 *              the same way for equal values. Rounding errors of about that size are what double precision
 *              makes anyway, so the digits on which the runs agree are the digits that are meaningful:
 *              where terms nearly cancel, or the result hangs on the last digit of an input, the runs
 *              differ early and the lost digits show. Several sizes and three runs, because two terms
 *              nudged alike would hide their own cancellation.
 */
export class RangeGuard {
  underflow = false;
  jitter = 0;
  /** The largest relative change between the last two refinements of an integral that had not settled when it was returned. */
  unsettled = 0;
  private state = 1;
  reset(jitter = 0): void { this.underflow = false; this.unsettled = 0; this.jitter = jitter; this.state = 0x9e3779b9 * (jitter + 1) >>> 0 || 1; }
  /** The next nudge of an operation's result: one rounding error down or up. */
  nudge(v: number): number {
    let x = this.state;
    x ^= x << 13; x >>>= 0; x ^= x >>> 17; x ^= x << 5; x >>>= 0;
    this.state = x;
    return v * NUDGES[x % 6];
  }
  /** The nudge of a value read from outside (an input, a constant): decided by the value, so equal values move together. */
  leaf(v: number): number {
    if (Number.isInteger(v) || !Number.isFinite(v)) return v;       // whole numbers are exact
    BITS_F[0] = v;
    let h = (BITS_U[0] ^ BITS_U[1] ^ Math.imul(this.jitter, 0x85ebca6b)) >>> 0;
    h ^= h >>> 16; h = Math.imul(h, 0x45d9f3b) >>> 0; h ^= h >>> 15;
    return v * NUDGES[(h >>> 0) % 6];
  }
}
/** The stability runs: how many, and the factors a value is nudged by (one to three units in the last place, either way). */
export const STABILITY_RUNS = [1, 2, 3];
const NUDGES = [-3, -2, -1, 1, 2, 3].map((n) => 1 + n * 2 ** -52);
const BITS_F = new Float64Array(1), BITS_U = new Uint32Array(BITS_F.buffer);

/** Functions whose value is rightly zero at some non-zero argument (log(1), floor(0.4), acos(1), a root, an integral of an odd function). */
const ZERO_IS_A_VALUE = new Set(["log", "log10", "log1p", "expm1", "floor", "ceil", "sign", "acos", "acosh", "asin", "atan", "atan2", "asinh", "atanh",
  "sin", "cos", "tan", "sinh", "tanh", "mpf", "re", "fabs", "sqrt", "cbrt", "findroot", "quad", "nsum", "lambertw", "loggamma"]);
/** Functions whose result is not nudged in a stability run: they return whole numbers, or pass a value through. */
const NOT_NUDGED = new Set(["floor", "ceil", "sign", "mpf", "re", "fabs"]);

/** Why a float64 result may not be shown as a number, or ok. */
export function judge(value: number, guard: RangeGuard): { ok: boolean; why?: "overflow" | "undefined" | "underflow" } {
  if (Number.isNaN(value)) return { ok: false, why: "undefined" };
  if (!Number.isFinite(value)) return { ok: false, why: "overflow" };
  if (value === 0 && guard.underflow) return { ok: false, why: "underflow" };
  if (value !== 0 && Math.abs(value) < MIN_NORMAL) return { ok: false, why: "underflow" };
  return { ok: true };
}

/**
 * How many digits of `value` are meaningful, given the values the stability runs gave (null for a
 * run that broke down). 15 at most. 0 when the result cannot be told from zero, or no run survived.
 */
export function meaningfulDigits(value: number, runs: (number | null)[]): number {
  const good = runs.filter((r): r is number => r !== null && Number.isFinite(r));
  if (!good.length) return 0;
  const spread = Math.max(...good.map((r) => Math.abs(r - value)));
  if (spread === 0) return 15;
  if (value === 0) return 0;
  // the nudges are several times larger than the rounding errors they stand for: 0.8 of a digit is given back
  return Math.max(0, Math.min(15, Math.floor(-Math.log10(spread / Math.abs(value)) + 0.8)));
}

function functionTable(deadline: Deadline, guard: RangeGuard): Record<string, Fn> {
  const num = (x: unknown): number => {
    if (typeof x !== "number") throw failed("a function was given something that is not a number");
    return x;
  };
  const wrap = (g: (...a: number[]) => number, arity: number[]): Fn => (...args) => {
    if (!arity.includes(args.length)) throw failed("a function was called with the wrong number of values");
    return g(...args.map(num));
  };
  // A function of non-zero arguments that returns zero, or a value too small for full precision, has run out of range
  // (exp(-800), erfc(40), a power), unless zero is one of its ordinary values.
  const watched = (name: string, fn: Fn): Fn => {
    const zeroOk = ZERO_IS_A_VALUE.has(name), still = NOT_NUDGED.has(name);
    return (...args) => {
      const v = fn(...args);
      if (!zeroOk && Math.abs(v) < MIN_NORMAL && args.every((x) => typeof x === "number" && x !== 0)) guard.underflow = true;
      return guard.jitter && !still ? guard.nudge(v) : v;
    };
  };
  const table: Record<string, Fn> = {
    mpf: wrap((x) => x, [1]),
    power: wrap((a, b) => {
      const v = Math.pow(a, b);
      if (Number.isNaN(v) && !Number.isNaN(a) && !Number.isNaN(b)) throw failed("a negative number raised to a fractional power");
      return v;
    }, [2]),
    exp: wrap(Math.exp, [1]), sin: wrap(Math.sin, [1]), cos: wrap(Math.cos, [1]), tan: wrap(Math.tan, [1]),
    asin: wrap(Math.asin, [1]), acos: wrap(Math.acos, [1]), atan: wrap(Math.atan, [1]),
    sinh: wrap(Math.sinh, [1]), cosh: wrap(Math.cosh, [1]), tanh: wrap(Math.tanh, [1]),
    asinh: wrap(Math.asinh, [1]), acosh: wrap(Math.acosh, [1]), atanh: wrap(Math.atanh, [1]),
    sqrt: wrap(Math.sqrt, [1]),
    cbrt: wrap((x) => { if (x < 0) throw failed("the cube root of a negative number (a complex number in the record's arithmetic)"); return Math.cbrt(x); }, [1]), fabs: wrap(Math.abs, [1]), re: wrap((x) => x, [1]),
    log: wrap((x, b) => (b === undefined ? Math.log(x) : Math.log(x) / Math.log(b)), [1, 2]),
    log10: wrap(Math.log10, [1]), log1p: wrap(Math.log1p, [1]), expm1: wrap(Math.expm1, [1]),
    atan2: wrap(Math.atan2, [2]), floor: wrap(Math.floor, [1]), ceil: wrap(Math.ceil, [1]), sign: wrap(Math.sign, [1]),
    erf: wrap(erf, [1]), erfc: wrap(erfc, [1]), gamma: wrap(gamma, [1]), loggamma: wrap(loggamma, [1]),
    lambertw: wrap(lambertw, [1]),
    quad: (f: any, limits: any) => quad(f, limits, deadline, guard),
    findroot: (f: any, x0: any) => findroot(f, x0, deadline),
    nsum: (f: any, limits: any) => nsum(f, limits, deadline),
  };
  for (const name of Object.keys(table)) table[name] = watched(name, table[name]);
  return table;
}

const CONSTANT_VALUES: Record<string, number> = { pi: Math.PI, euler: 0.5772156649015329, inf: Infinity, e: Math.E };

/** Turn a checked tree into a function of a name -> number environment. The tree is interpreted; nothing is executed. */
export function build(parsed: Parsed, deadline: Deadline, guard: RangeGuard = new RangeGuard()): (env: Record<string, number>) => number {
  for (const name of parsed.mpNames) {
    if (!CONSTANT_NAMES.has(name) && !FLOAT_FUNCTIONS.has(name)) throw needsMp(name);
  }
  const table = functionTable(deadline, guard);
  type Env = Record<string, number>;
  const comp = (node: Node): ((env: Env) => any) => {
    switch (node.t) {
      case "num": { const v = node.v; return () => (guard.jitter ? guard.leaf(v) : v); }
      case "name": { const id = node.id; return (env) => env[id]; }
      case "const": { const v = CONSTANT_VALUES[node.name]; return () => (guard.jitter ? guard.leaf(v) : v); }
      case "neg": { const x = comp(node.x); return (env) => -x(env); }
      case "bin": {
        const l = comp(node.l), r = comp(node.r);
        switch (node.op) {
          case "+": return (env) => { const s = l(env) + r(env); return guard.jitter ? guard.nudge(s) : s; };
          case "-": return (env) => { const s = l(env) - r(env); return guard.jitter ? guard.nudge(s) : s; };
          case "*": return (env) => {
            const a = l(env), b = r(env), p = a * b;
            if (Math.abs(p) < MIN_NORMAL && a !== 0 && b !== 0) guard.underflow = true;
            return guard.jitter ? guard.nudge(p) : p;
          };
          case "/": return (env) => {
            const d = r(env);
            if (d === 0) throw failed("division by zero");
            const a = l(env), q = a / d;
            if (Math.abs(q) < MIN_NORMAL && a !== 0) guard.underflow = true;
            return guard.jitter ? guard.nudge(q) : q;
          };
          default: return (env) => table.power(l(env), r(env));
        }
      }
      case "call": {
        const fn = table[node.fn];
        const parts = node.args.map(comp);
        return (env) => { deadline.check(); return fn(...parts.map((p) => p(env))); };
      }
      case "lambda": {
        const names = node.params, body = comp(node.body);
        return (env) => (...values: number[]) => {
          deadline.check();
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
      if (typeof values[n] !== "number") throw invalid("missing values for: " + names.filter((x) => typeof values[x] !== "number").join(", "));
      env[n] = values[n];
    }
    let out: unknown;
    try {
      out = body(env);
    } catch (e) {
      if (e instanceof StoodfastError) throw e;
      if (e instanceof RangeError) throw failed("the expression is nested too deeply");
      throw failed((e as Error)?.name ?? "error");
    }
    if (typeof out !== "number") throw failed("the formula did not produce a number");
    return out;
  };
}

/** A user-supplied input: a finite number or a decimal string. */
export function readNumber(name: string, value: unknown, maxChars = 400): number {
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw invalid(`input '${name}' must be finite`);
    return value;
  }
  if (typeof value !== "string") throw invalid(`input '${name}' must be a number or a decimal string`);
  const text = value.trim();
  if (text.length > maxChars) throw invalid(`input '${name}' is too long (limit ${maxChars} characters)`);
  if (!NUMBER_RE.test(text)) {
    throw invalid(`input '${name}' is not a decimal number: ${JSON.stringify(text.slice(0, 40))}`, "use forms like 3, 0.00012 or 1.2e-4");
  }
  const v = Number(text);
  if (!Number.isFinite(v)) throw invalid(`input '${name}' is outside the range of float64`);
  return v;
}

/**
 * A constant's definition from the constants table: a decimal number, or an arithmetic
 * expression in other constants and pi (for example 'h/(2*pi)'). Parsed by the same
 * whitelist parser; only + - * / ^ and names of known constants are accepted.
 */
export function constantValue(expr: string, known: Record<string, number>): number {
  const text = String(expr).trim();
  if (NUMBER_RE.test(text)) return Number(text);
  if (text.length > 200) throw unsafe("constant definition too long");
  if (!/^[A-Za-z0-9_+\-*/^(). ]+$/.test(text)) throw unsafe("constant definition has characters that are not allowed");
  const names = [...new Set(text.match(/(?<![0-9.A-Za-z_])[A-Za-z_][A-Za-z0-9_]*/g) ?? [])];
  for (const n of names) if (n !== "pi" && !(n in known)) throw unsafe(`constant definition: unknown name ${JSON.stringify(n.slice(0, 40))}`);
  const args = names.filter((n) => n !== "pi");
  const source = `def c(${args.join(", ")}):\n    return ${text.replace(/\^/g, "**").replace(/(?<![0-9.A-Za-z_])pi(?![A-Za-z0-9_])/g, "mp.pi")}\n`;
  const fn = build(parse(source), new Deadline(1000));
  return fn(Object.fromEntries(args.map((n) => [n, known[n]])));
}
