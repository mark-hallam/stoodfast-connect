/** Test helpers: a fetch that serves spec/fixtures/site as if it were stoodfast.com. No test touches the network. */
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { Library } from "../src/actions.ts";
import type { LibraryOptions } from "../src/actions.ts";

export const ROOT = fileURLToPath(new URL("../../", import.meta.url));
// STOODFAST_TEST_SITE: a folder to serve in place of the fixture cut (a whole build of the site), to run the suites against it
export const SITE = process.env.STOODFAST_TEST_SITE ? process.env.STOODFAST_TEST_SITE.replace(/\/*$/, "/") : ROOT + "spec/fixtures/site/";
export const OVERLAY = ROOT + "spec/fixtures/overlay/";
/** The files that differ when the site's status wording is "exact as written" (see spec/fixtures/README.md). */
export const AS_WRITTEN = ROOT + "spec/fixtures/exact-as-written/";

/** A few records in each shape of test values (see spec/fixtures/README.md). */
export type Shape = "exact-inputs" | "float-inputs";

export interface FakeSite {
  fetch: typeof fetch;
  requests: string[];
  /** path -> body (string), or null for a 404, or a Response factory */
  overrides: Map<string, string | null | (() => Response)>;
}

/** Paths of the site's newer index and claim files; `shards: false` hides them, to act as a site without them. */
const NEWER = /^(?:formulas\/(?:aliases|keywords|symbols|alpha|fields|quantities)\/|formulas\/(?:aliases|lookup)\.json$|claims\/)/;

export function fakeSite(options: { overlay?: boolean; shards?: boolean; asWritten?: boolean; shape?: Shape } = {}): FakeSite {
  const site: FakeSite = { requests: [], overrides: new Map(), fetch: undefined as unknown as typeof fetch };
  site.fetch = (async (input: RequestInfo | URL): Promise<Response> => {
    const url = new URL(String(input));
    if (url.origin !== "https://stoodfast.com") throw new TypeError("test fetch: unexpected host " + url.origin);
    const path = url.pathname.replace(/^\//, "");
    site.requests.push(path);
    if (options.shards === false && NEWER.test(path) && !site.overrides.has(path)) {
      // the overlay's flat index files (formulas/aliases.json and friends) are the older layout and stay visible
      if (!(options.overlay && /^formulas\/(?:aliases|symbols|quantities)\.json$/.test(path))) return new Response("not found", { status: 404 });
    }
    if (site.overrides.has(path)) {
      const o = site.overrides.get(path)!;
      if (o === null) return new Response("not found", { status: 404 });
      if (typeof o === "function") return o();
      return new Response(o, { status: 200, headers: { "content-type": "application/json" } });
    }
    for (const base of options.shape ? [`${ROOT}spec/fixtures/${options.shape}/`, SITE] : options.asWritten ? [AS_WRITTEN, SITE] : options.overlay ? [OVERLAY, SITE] : [SITE]) {
      try {
        const bytes = await readFile(base + path);
        return new Response(bytes, { status: 200, headers: { "content-type": path.endsWith(".json") ? "application/json" : "text/plain" } });
      } catch { /* try the next base */ }
    }
    return new Response("not found", { status: 404 });
  }) as typeof fetch;
  return site;
}

export function fixtureLibrary(options: { overlay?: boolean; shards?: boolean; asWritten?: boolean; shape?: Shape; wide?: boolean; library?: LibraryOptions } = {}): { lib: Library; site: FakeSite } {
  const site = fakeSite(options);
  return { lib: new Library({ fetch: site.fetch, wide: options.wide ?? true, ...options.library }), site };   // wide: false = the double-precision calculator alone
}

export async function fixtureRecord(id: string): Promise<any> {
  return JSON.parse(await readFile(`${SITE}formulas/${id}.json`, "utf8"));
}
