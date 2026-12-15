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
  // an elementary form: the decimal calculator gives the 30 digits asked for by default. The input came as a
  // number, so it is the float64 value of 1e-4 (0.000100000000000000004792...), and the result says so.
  assert.equal(value.data.digits, 30);
  assert.equal(value.data.backend, "decimal");
  assert.equal(value.data.certainty, "computed, not proven");
  assert.ok(value.data.value.startsWith("1.0664258606640422460"), value.data.value);
  assert.equal(value.data.inputs_read.S.read_as, "float64 value given");
  assert.ok(value.data.warnings.some((w: string) => w.includes("floating-point number")));
  const exact = await sf.evaluate({ id: "hall-factor", inputs: { S: "0.0001" }, digits: 50 });
  assert.equal(exact.data.value, "1.0664258606640422419533914284892453588087075926451");      // the digits the Python package proves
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
