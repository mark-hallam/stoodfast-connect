// Search: the tokeniser, the tolerant reader of the site's index files, and their use when present.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { accuracyOf, normaliseStatus } from "../src/accuracy.ts";
import { normalizeSiteIndex, symbolKey, tokens } from "../src/search.ts";
import { fixtureLibrary, fixtureRecord, OVERLAY } from "./helpers.ts";

const ids = (r: any): string[] => r.data.results.map((h: any) => h.id);

test("tokeniser: same folding as the Python implementation", () => {
  assert.deepEqual(tokens("Colebrook–White friction factors"), ["colebrook", "white", "friction", "factor"]);
  assert.deepEqual(tokens("η of the Schrödinger équation"), ["eta", "schrodinger", "equation"]);
  assert.equal(symbolKey("r_{H}"), symbolKey(" r_H "));
  assert.notEqual(symbolKey("r_H"), symbolKey("R_H"));
});

test("site index files are read whatever their shape", () => {
  const known = new Set(["hall-factor", "kepler", "blackbody", "colebrook-friction-factor", "haaland-friction-factor", "zt-seebeck"]);
  const load = (name: string) => JSON.parse(readFileSync(`${OVERLAY}formulas/${name}`, "utf8"));
  assert.deepEqual(normalizeSiteIndex(load("symbols.json"), known),
    { r_H: ["hall-factor"], Re: ["colebrook-friction-factor", "haaland-friction-factor"], ZT: ["zt-seebeck"] });
  assert.deepEqual(normalizeSiteIndex(load("aliases.json"), known),
    { "Moody friction factor": ["colebrook-friction-factor"], "Planck's law": ["blackbody"], "Third law of planetary motion": ["kepler"] });
  assert.deepEqual(normalizeSiteIndex(load("quantities.json"), known),
    { "Hall scattering factor": ["hall-factor"], "orbital period": ["kepler"], "spectral radiance": ["blackbody"] });
  assert.deepEqual(normalizeSiteIndex({ r_H: "hall-factor", x: { ids: ["kepler"], meaning: "m" } }, known), { r_H: ["hall-factor"], x: ["kepler"] });
  for (const junk of [null, 3, "text", [], {}, [1, 2], { symbols: 5 }, { a: { b: { c: { d: { e: ["kepler"] } } } } }, { __proto__: ["kepler"] }]) {
    assert.deepEqual(normalizeSiteIndex(junk, known), {});
  }
});

test("the site's alias, symbol and quantity indexes are used when it serves them", async () => {
  const { lib } = fixtureLibrary({ overlay: true });
  assert.equal(ids(await lib.run("search_formulas", { query: "Planck's law" }))[0], "blackbody");
  assert.equal(ids(await lib.run("search_formulas", { query: "spectral radiance" }))[0], "blackbody");
  assert.deepEqual(ids(await lib.run("search_formulas", { symbol: "ZT" })), ["zt-seebeck"]);
  const bySymbol: any = await lib.run("search_formulas", { query: "r_H" });
  assert.equal(bySymbol.data.results[0].id, "hall-factor");
  assert.equal(bySymbol.data.results[0].matched_symbol, "r_H");
});

test("without those files, search still works from the catalogue, and says what a status rests on", async () => {
  const { lib, site } = fixtureLibrary();
  const r: any = await lib.run("search_formulas", { query: "hall factor" });
  assert.equal(r.data.results[0].id, "hall-factor");
  assert.equal(r.data.results[0].accuracy.basis, "catalogue summary");
  assert.equal(r.data.results[0].coverage, 1);
  assert.deepEqual((await lib.run("search_formulas", { symbol: "ZT" }) as any).data.results, []);
  const partial: any = await lib.run("search_formulas", { query: "hall zzqx" });
  assert.match(partial.data.note, /partial matches/);
  await lib.run("search_formulas", { query: "kepler" });
  assert.equal(site.requests.filter((p) => p === "formulas/catalog.json").length, 1);        // the index is built once
  const status: any = await lib.run("search_formulas", { status: "proven", limit: 50 });
  assert.ok(ids(status).includes("hall-factor") && status.data.results.every((h: any) => h.accuracy.status === "proven"));
});

test("accuracy: statuses are never promoted", async () => {
  const record = await fixtureRecord("zt-seebeck");
  assert.equal(accuracyOf(record, null).status, "measured");
  assert.equal(accuracyOf({ ...record, proven_error_bound: { proven: false, bound: 1e-9, error_status: "measured" } }, null).status, "measured");
  const heldFixed = accuracyOf({ ...record, proven_error_bound: { proven: true, bound: 1e-9, error_status: "proven", fixed: { T: 4 } } }, null);
  assert.equal(heldFixed.status, "measured");
  assert.deepEqual((heldFixed.also_proven as any).fixed, { T: 4 });
  assert.equal(accuracyOf({ id: "x" }, null).status, "unknown");
  assert.equal(accuracyOf({ id: "x" }, null).quote, "no accuracy on record");
  for (const [text, want] of [["proven", "proven"], ["not proven", null], ["unproven", null], ["measured: grid", "measured"],
    ["agrees with measurements", "measured"], ["exact closed form", "exact"], ["reported by the authors, not independently confirmed", "reported"],
    ["machine-checked by Stoodfast, awaiting outside review", "machine-checked"], ["classical", null], ["", null], [null, null], ["not yet judged", null]] as const) {
    assert.equal(normaliseStatus(text), want, String(text));
  }
});

test("the record's own accuracy object and license field win when present", async () => {
  const { lib, site } = fixtureLibrary();
  const newer = await fixtureRecord("zt-seebeck");
  newer.accuracy = { status: "measured", value: 0.0005, text: "0.05%", range: { S: [1e-5, 1e-3] }, evidence_url: "https://stoodfast.com/records/zt-seebeck/Z7-f2b2dd76.html" };
  newer.license = "CC0-1.0";
  newer.license_url = "https://creativecommons.org/publicdomain/zero/1.0/";
  site.overrides.set("formulas/zt-seebeck.json", JSON.stringify(newer));
  const r: any = await lib.run("get_accuracy", { id: "zt-seebeck" });
  assert.equal(r.data.basis, "record accuracy object");
  assert.equal(r.data.value, 0.0005);
  assert.deepEqual(r.data.range, { S: [1e-5, 1e-3] });
  assert.equal(r.data.evidence_url, "https://stoodfast.com/records/zt-seebeck/Z7-f2b2dd76.html");
  assert.equal(r.citation.license, "CC0-1.0");
  const c: any = await lib.run("cite_formula", { id: "zt-seebeck" });
  assert.equal(c.data.license, "CC0-1.0");
  assert.match(c.data.bibtex, /CC0-1\.0/);
});

test("explicit claim links win over word matching", async () => {
  const { lib, site } = fixtureLibrary();
  const linked = await fixtureRecord("colebrook-friction-factor");
  linked.claims = ["colebrook-swamee-jain"];
  site.overrides.set("formulas/colebrook-friction-factor.json", JSON.stringify(linked));
  const acc: any = await lib.run("get_accuracy", { id: "colebrook-friction-factor" });
  assert.deepEqual(acc.data.audited_claims.map((c: any) => c.id), ["colebrook-swamee-jain"]);
  assert.deepEqual(acc.data.possibly_related_claims.map((c: any) => c.id), ["colebrook-haaland"]);
});
