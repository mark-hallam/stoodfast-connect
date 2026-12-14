// The fetch store: path guard, caching, and what it refuses.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { StoodfastError } from "../src/spec.ts";
import { checkPath, parseSiteJson, Store } from "../src/store.ts";
import { fakeSite, SITE } from "./helpers.ts";

const codeOf = async (p: Promise<unknown>) => { try { await p; return "no error"; } catch (e) { return e instanceof StoodfastError ? e.code : "threw " + String(e); } };

test("paths outside the site layout are refused before any request", async () => {
  const site = fakeSite();
  const store = new Store({ fetch: site.fetch });
  for (const bad of ["../secret.json", "formulas/../../x.json", "/etc/passwd", "formulas//x.json", "formulas/x.html", "formulas/x.json?y=1",
    "formulas/X.json", "http://evil.example/x.json", "formulas/a/b/c.json", "formulas/x.json\u0000", "formulas\\x.json", "", "formulas/.json",
    "formulas/aliases/../x.json", "formulas/x.1000.json", "claims/x.1.2.json", "formulas/a.b.json", 5, null]) {
    assert.throws(() => checkPath(bad), /not a Stoodfast document path/, String(bad));
    assert.equal(await codeOf(store.read(bad as string)), "invalid_input");
  }
  assert.equal(site.requests.length, 0);
  for (const good of ["llms.txt", "stoodfast.json", "formulas/catalog.json", "formulas/hall-factor.json", "formulas/pure/hall-factor.json",
    "formulas/fields/atmospheric-physics.json", "published-claims.json", "claims/cooper-jacob.json", "claims/index.json",
    "formulas/aliases/ha.1.json", "formulas/keywords/fr.3.json", "formulas/symbols/r.json", "formulas/alpha/c.1.json", "formulas/hall-factor.bib"]) {
    assert.equal(checkPath(good), good);
  }
});

test("the base URL must be https, or http on localhost", () => {
  for (const bad of ["http://stoodfast.com", "ftp://stoodfast.com", "file:///etc", "http://169.254.169.254", "javascript:alert(1)", "not a url"]) {
    assert.throws(() => new Store({ baseUrl: bad }), /base URL/, bad);
  }
  new Store({ baseUrl: "http://127.0.0.1:9" });
  new Store({ baseUrl: "https://stoodfast.com/" });
});

test("documents carry url, hash of the exact bytes, date and origin; repeats come from memory", async () => {
  const site = fakeSite();
  const store = new Store({ fetch: site.fetch });
  const first = await store.read("formulas/hall-factor.json");
  const bytes = readFileSync(SITE + "formulas/hall-factor.json");
  assert.equal(first.sha256, createHash("sha256").update(bytes).digest("hex"));
  assert.equal(first.url, "https://stoodfast.com/formulas/hall-factor.json");
  assert.equal(first.origin, "live");
  assert.match(first.retrieved, /^\d{4}-\d{2}-\d{2}$/);
  const again = await store.read("formulas/hall-factor.json");
  assert.equal(again.origin, "cache");
  assert.equal(again.sha256, first.sha256);
  await Promise.all([store.read("formulas/kepler.json"), store.read("formulas/kepler.json"), store.readJson("formulas/kepler.json")]);
  assert.deepEqual(site.requests, ["formulas/hall-factor.json", "formulas/kepler.json"]);      // concurrent reads share one request
});

test("a missing file is not_found, remembered, and tryJson gives nulls", async () => {
  const site = fakeSite();
  const store = new Store({ fetch: site.fetch });
  assert.equal(await codeOf(store.read("formulas/never-existed.json")), "not_found");
  assert.deepEqual(await store.tryJson("formulas/never-existed.json"), [null, null]);
  assert.deepEqual(await store.tryJson("formulas/symbols.json"), [null, null]);
  assert.equal(site.requests.filter((p) => p === "formulas/never-existed.json").length, 1);
});

test("the cache expires and is bounded", async () => {
  const site = fakeSite();
  const store = new Store({ fetch: site.fetch, cacheTtlMs: 0, maxEntries: 2 });
  await store.read("formulas/kepler.json");
  await store.read("formulas/kepler.json");
  assert.equal(site.requests.length, 2);
  const bounded = new Store({ fetch: site.fetch, maxEntries: 2 });
  for (const id of ["kepler", "hall-factor", "blackbody", "kepler"]) await bounded.read(`formulas/${id}.json`);
  assert.equal(site.requests.length, 6);            // kepler was evicted and fetched again
});

test("bad answers from the site are refused, not passed on", async () => {
  const site = fakeSite();
  site.overrides.set("formulas/kepler.json", "<html>not json</html>");
  site.overrides.set("formulas/blackbody.json", () => new Response("", { status: 500 }));
  site.overrides.set("formulas/zt-seebeck.json", () => new Response(null, { status: 302, headers: { location: "https://evil.example/x" } }));
  site.overrides.set("formulas/hall-factor.json", () => new Response("x".repeat(5000)));
  const store = new Store({ fetch: site.fetch, maxBytes: 1000 });
  for (const id of ["kepler", "blackbody", "zt-seebeck", "hall-factor"]) {
    assert.equal(await codeOf(store.read(`formulas/${id}.json`)), "unavailable", id);
  }
  const down = new Store({ fetch: (async () => { throw new TypeError("network down"); }) as typeof fetch });
  assert.equal(await codeOf(down.read("llms.txt")), "unavailable");
});

test("only the query path is sent: no cookies, no credentials, no extra headers", async () => {
  const seen: { url: string; init?: RequestInit }[] = [];
  const store = new Store({ fetch: (async (url: any, init?: RequestInit) => { seen.push({ url: String(url), init }); return new Response("{}"); }) as typeof fetch });
  await store.read("formulas/hall-factor.json");
  assert.equal(seen[0].url, "https://stoodfast.com/formulas/hall-factor.json");
  assert.deepEqual(Object.keys(seen[0].init?.headers ?? {}), ["Accept"]);
  assert.equal(seen[0].init?.redirect, "manual");
  assert.equal(seen[0].init?.method, undefined);
  assert.equal(seen[0].init?.body, undefined);
});

test("a site file with a bare Infinity or NaN is still read (as null), and strings are left alone", async () => {
  assert.deepEqual(parseSiteJson('{"a": Infinity, "b": [-Infinity, NaN, 1], "c": "Infinity and NaN in \\"text\\" stay", "d": 1e3}'),
    { a: null, b: [null, null, 1], c: 'Infinity and NaN in "text" stay', d: 1000 });
  assert.throws(() => parseSiteJson("<html>Infinity</html>"));
  assert.throws(() => parseSiteJson('{"a": }'));
  // a real record on the site has carried this: it must be readable, and results must stay strict JSON
  const site = fakeSite();
  const store = new Store({ fetch: site.fetch });
  const [record] = await store.readJson("formulas/seebeck-mass.json");
  assert.equal(record.id, "seebeck-mass");
  assert.doesNotThrow(() => JSON.parse(JSON.stringify(record)));
});
