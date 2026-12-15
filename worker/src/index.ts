/**
 * Cloudflare Worker entry: the Stoodfast connector at the edge. See handler.ts.
 * Variables (wrangler.toml [vars]), all optional and none secret:
 *   STOODFAST_BASE_URL   where the data is read from (default https://stoodfast.com)
 *   CACHE_TTL_SECONDS    how long a fetched document is reused (default 600)
 *   EVAL_TIME_LIMIT_MS   time allowed for one formula evaluation (default 2000)
 *   EVAL_MAX_STEPS       most evaluation steps per request (default 5000: about 1 ms of processor time, see
 *                        HOSTING.md). On Workers the clock stands still while code runs, so this count, not the
 *                        time limit, is what keeps a calculation inside the plan's processor-time budget.
 */
import openapi from "../../openapi/openapi-connector.json" with { type: "json" };
import { env as settings } from "cloudflare:workers";
import arb from "../../wasm/dist/stoodfast-arb.wasm";
import { createHandler, HOSTED_FUEL, warmUp } from "./handler.ts";
import { Prover } from "../../js/src/arb.ts";
import { parse } from "../../js/src/evaluate.ts";
import { warmUpWide } from "../../js/src/wide.ts";

// While the Worker starts (outside any request; the limit there is one second, and this takes a few milliseconds),
// run the decimal arithmetic once so that its code is compiled. The first decimal answer of a fresh isolate then
// costs about what later ones do. Measured in HOSTING.md.
try { warmUpWide(parse); } catch { /* the calculator still works, only slower the first time */ }

// The proving engine (Arb, compiled to WebAssembly: see wasm/) is compiled by the platform once per isolate, when the
// Worker starts. Its code is then run once here, for the same reason. PROVEN_CALCULATOR = "off" leaves it untouched.
let prover: Prover | undefined;
if ((settings as Env).PROVEN_CALCULATOR !== "off") {
  try {
    prover = new Prover(arb);
    prover.warmUp(parse);
  } catch { prover = undefined; }                                    // no engine, no proofs: results say "computed, not proven"
}
if (prover) prover.fuel = HOSTED_FUEL;
try { await warmUp(prover); } catch { /* everything still works, only slower the first time */ }

interface Env {
  STOODFAST_BASE_URL?: string;
  CACHE_TTL_SECONDS?: string;
  EVAL_TIME_LIMIT_MS?: string;
  EVAL_MAX_STEPS?: string;
  /** "false" only under `wrangler dev`, which hands the Worker an http address. */
  REQUIRE_HTTPS?: string;
  /** "off" switches the proving calculator off: every result is then "computed, not proven", as before 0.1.4. */
  PROVEN_CALCULATOR?: string;
  /** Work a proof may spend on one request, in units of fuel (see HOSTING.md). */
  PROVEN_FUEL?: string;
  /** "off" switches the decimal calculator off (double precision alone, as before 0.1.3). */
  WIDE_CALCULATOR?: string;
  /** Work the decimal calculator may spend on one request (default 800; see HOSTING.md). */
  WIDE_BUDGET?: string;
  /** Most digits the decimal calculator shows (default 15). */
  WIDE_DIGITS?: string;
}

let handler: ((request: Request) => Promise<Response>) | undefined;
let handlerKey = "";

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const ttl = Math.max(60, Math.min(Number(env.CACHE_TTL_SECONDS ?? "600") || 600, 86_400));
    const key = `${env.STOODFAST_BASE_URL ?? ""}|${ttl}|${env.EVAL_TIME_LIMIT_MS ?? ""}|${env.EVAL_MAX_STEPS ?? ""}|${env.REQUIRE_HTTPS ?? ""}|${env.WIDE_CALCULATOR ?? ""}|${env.WIDE_BUDGET ?? ""}|${env.WIDE_DIGITS ?? ""}|${env.PROVEN_CALCULATOR ?? ""}|${env.PROVEN_FUEL ?? ""}`;
    if (!handler || handlerKey !== key) {
      if (prover) prover.fuel = Math.max(1000, Math.min(Number(env.PROVEN_FUEL) || HOSTED_FUEL, 2_000_000_000));
      // One handler per isolate: its in-memory cache and search index are reused across requests.
      handler = createHandler({
        baseUrl: env.STOODFAST_BASE_URL || undefined,
        cacheTtlMs: ttl * 1000,
        evalTimeLimitMs: Math.max(10, Math.min(Number(env.EVAL_TIME_LIMIT_MS ?? "2000") || 2000, 20_000)),
        evalMaxSteps: Math.max(100, Math.min(Number(env.EVAL_MAX_STEPS ?? "5000") || 5000, 1_000_000_000)),
        openapi,
        requireHttps: env.REQUIRE_HTTPS !== "false",
        prover: env.PROVEN_CALCULATOR === "off" ? undefined : prover,
        wide: {
          ...(env.WIDE_CALCULATOR === "off" ? { wide: false } : {}),
          ...(Number(env.WIDE_BUDGET) > 0 ? { wideBudget: Math.min(Number(env.WIDE_BUDGET), 1_000_000) } : {}),
          ...(Number(env.WIDE_DIGITS) >= 6 ? { wideDigitsMax: Math.min(Number(env.WIDE_DIGITS), 50), wideDigitsOnRefusal: Math.min(Number(env.WIDE_DIGITS), 50) } : {}),
        },
        // Subrequests to the site go through Cloudflare's edge cache as well.
        fetch: (input, init) => fetch(input, { ...init, cf: { cacheTtl: ttl, cacheEverything: true } } as RequestInit),
      });
      handlerKey = key;
    }
    return handler(request);
  },
};

/** For measuring (scripts/measure-entry.ts): the proving calculator of this isolate, if there is one. */
export const proverInUse = (): Prover | undefined => prover;
