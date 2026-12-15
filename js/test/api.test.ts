// The public API of @stoodfast/formulas.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { createClient, SPEC, StoodfastError } from "../src/index.ts";
import { fakeSite, ROOT } from "./helpers.ts";

test("search, get, accuracy, cite, claims, related and evaluate return the envelope", async () => {
  const site = fakeSite();
  const sf = createClient({ fetch: site.fetch });
  const hits = await sf.search("hall factor", { limit: 3 });
  assert.equal(hits.data.results[0].id, "hall-factor");
  assert.equal(hits.data.results[0].accuracy.status, "proven");
  assert.equal((await sf.search({ query: "friction", field: "fluids" })).ok, true);
  const record = await sf.get("hall-factor");
  assert.equal(record.data.title, "Hall factor");
  assert.equal(record.citation.url, "https://stoodfast.com/formulas/hall-factor.json");
  assert.equal(record.citation.license, "CC-BY-4.0");
  assert.equal((await sf.get("hall-factor", { detail: "full" })).data.record.id, "hall-factor");
  const acc = await sf.accuracy("hall-factor");
  assert.equal(acc.data.status, "proven");
  assert.match(acc.data.quote, /^proven <= 0\.0055% \(relative error\) for /);
  assert.match((await sf.cite("hall-factor", "bibtex")).data.bibtex, /@misc\{stoodfast_hall_factor,/);
  assert.equal((await sf.claims({ id: "cooper-jacob" })).data.kind, "claim");
  assert.equal((await sf.related("hall-factor", { limit: 2 })).data.related.length, 2);
  const value = await sf.evaluate({ id: "hall-factor", inputs: { S: 1e-4 } });
  assert.ok(Math.abs(value.data.value_float - 1.0664258606640422) < 1e-12);
  assert.ok(value.data.digits >= 13 && value.data.digits <= 15);        // the digits double precision can vouch for here
  assert.ok("1.06642586066404224".startsWith(value.data.value.slice(0, value.data.digits)), value.data.value);     // and every one shown is right
  assert.ok(value.data.warnings.some((w: string) => w.includes("float64")));
});

test("failures reject with a coded error; run() never rejects", async () => {
  const sf = createClient({ fetch: fakeSite().fetch });
  await assert.rejects(sf.get("no-such-formula"), (e: unknown) => e instanceof StoodfastError && e.code === "not_found");
  await assert.rejects(sf.get("../etc/passwd"), (e: unknown) => e instanceof StoodfastError && e.code === "invalid_input");
  const r = await sf.run("get_formula", { id: "no-such-formula" });
  assert.equal(r.ok, false);
  assert.equal((await sf.run("__proto__", {})).ok, false);
  assert.equal((await sf.run("constructor", {})).ok, false);
  assert.equal((await sf.run("get_formula", null as any)).ok, false);
});

test("the generated spec module is the shared spec", () => {
  const shared = JSON.parse(readFileSync(ROOT + "spec/actions.json", "utf8"));
  assert.deepEqual(SPEC, shared, "js/src/spec.generated.ts is out of date: run scripts/sync_spec.py");
  assert.equal(SPEC.license.data.spdx, "CC-BY-4.0");
  assert.equal(SPEC.license.data.attribution, "Stoodfast (stoodfast.com), by Mark Hallam");
});

test("the package has no runtime dependencies", () => {
  const pkg = JSON.parse(readFileSync(ROOT + "js/package.json", "utf8"));
  assert.equal(pkg.dependencies, undefined);
  assert.equal(pkg.name, "@stoodfast/formulas");
});
