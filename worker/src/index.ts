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
import { createHandler } from "./handler.ts";

interface Env {
  STOODFAST_BASE_URL?: string;
  CACHE_TTL_SECONDS?: string;
  EVAL_TIME_LIMIT_MS?: string;
  EVAL_MAX_STEPS?: string;
  /** "false" only under `wrangler dev`, which hands the Worker an http address. */
  REQUIRE_HTTPS?: string;
}

let handler: ((request: Request) => Promise<Response>) | undefined;
let handlerKey = "";

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const ttl = Math.max(60, Math.min(Number(env.CACHE_TTL_SECONDS ?? "600") || 600, 86_400));
    const key = `${env.STOODFAST_BASE_URL ?? ""}|${ttl}|${env.EVAL_TIME_LIMIT_MS ?? ""}|${env.EVAL_MAX_STEPS ?? ""}|${env.REQUIRE_HTTPS ?? ""}`;
    if (!handler || handlerKey !== key) {
      // One handler per isolate: its in-memory cache and search index are reused across requests.
      handler = createHandler({
        baseUrl: env.STOODFAST_BASE_URL || undefined,
        cacheTtlMs: ttl * 1000,
        evalTimeLimitMs: Math.max(10, Math.min(Number(env.EVAL_TIME_LIMIT_MS ?? "2000") || 2000, 20_000)),
        evalMaxSteps: Math.max(100, Math.min(Number(env.EVAL_MAX_STEPS ?? "5000") || 5000, 1_000_000_000)),
        openapi,
        requireHttps: env.REQUIRE_HTTPS !== "false",
        // Subrequests to the site go through Cloudflare's edge cache as well.
        fetch: (input, init) => fetch(input, { ...init, cf: { cacheTtl: ttl, cacheEverything: true } } as RequestInit),
      });
      handlerKey = key;
    }
    return handler(request);
  },
};
