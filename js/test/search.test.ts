// Search: the tokeniser, the tolerant reader of the site's index files, and their use when present.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { accuracyOf, normaliseStatus } from "../src/accuracy.ts";
import { normalizeSiteIndex, symbolKey, tokens } from "../src/search.ts";
import { fixtureLibrary, fixtureRecord, OVERLAY, SITE } from "./helpers.ts";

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

test("older flat alias, symbol and quantity files are used when a site serves those instead", async () => {
  const { lib } = fixtureLibrary({ overlay: true, shards: false });
  assert.equal(ids(await lib.run("search_formulas", { query: "Planck's law" }))[0], "blackbody");
  assert.equal(ids(await lib.run("search_formulas", { query: "spectral radiance" }))[0], "blackbody");
  assert.deepEqual(ids(await lib.run("search_formulas", { symbol: "ZT" })), ["zt-seebeck"]);
  const bySymbol: any = await lib.run("search_formulas", { query: "r_H" });
  assert.equal(bySymbol.data.results[0].id, "hall-factor");
  assert.equal(bySymbol.data.results[0].matched_symbol, "r_H");
});

test("without any index files, search still works from the catalogue, and says what a status rests on", async () => {
  const { lib, site } = fixtureLibrary({ shards: false });
  const r: any = await lib.run("search_formulas", { query: "hall factor" });
  assert.equal(r.data.results[0].id, "hall-factor");
  assert.equal(r.data.results[0].accuracy.basis, "catalogue summary");
  assert.equal(r.data.results[0].coverage, 1);
  assert.deepEqual((await lib.run("search_formulas", { symbol: "ZT" }) as any).data.results, []);
  const partial: any = await lib.run("search_formulas", { query: "hall zzqx" });
  assert.deepEqual(partial.data.results, []);                      // one word of two is never a result
  assert.match(partial.data.note, /Not in the Stoodfast library/);
  assert.deepEqual(partial.data.unmatched_words, ["zzqx"]);
  assert.ok(partial.data.near_matches.some((n: any) => n.id === "hall-factor" && n.missing_words[0] === "zzqx"));
  const prefix: any = await lib.run("search_formulas", { query: "colebr" });       // the start of a word is not the word
  assert.deepEqual(prefix.data.results, []);
  assert.ok(prefix.data.near_matches.some((n: any) => n.id === "colebrook-friction-factor"));
  assert.deepEqual((await lib.run("search_formulas", { query: "of the" }) as any).data.results, []);
  await lib.run("search_formulas", { query: "kepler" });
  assert.equal(site.requests.filter((p) => p === "formulas/catalog.json").length, 1);        // the index is built once
  const status: any = await lib.run("search_formulas", { status: "proven", limit: 15 });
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

test("claims are linked to formulas only where the site says so", async () => {
  const { lib, site } = fixtureLibrary();
  const acc: any = await lib.run("get_accuracy", { id: "colebrook-friction-factor" });
  assert.deepEqual(acc.data.audited_claims.map((c: any) => c.id).slice(0, 2), ["colebrook-swamee-jain", "colebrook-haaland"]);
  assert.equal(acc.data.audited_claims.length, 8);
  assert.ok(!("possibly_related_claims" in acc.data));
  // two formulas carry the name Peters; the audits belong to one of them, and the site says which
  const wrong: any = await lib.run("get_claims", { id: "bradt-peters-reaction-cross-section" });
  assert.deepEqual(wrong.data.claims, []);
  const wrongAcc: any = await lib.run("get_accuracy", { id: "bradt-peters-reaction-cross-section" });
  assert.ok(!("audited_claims" in wrongAcc.data));
  const right: any = await lib.run("get_claims", { id: "peters-eccentric-inspiral-time" });
  assert.equal(right.data.count, 7);
  assert.ok(right.data.claims.every((c: any) => c.match === "linked" && c.id.startsWith("peters-")));
  for (const id of ["peters-mandel", "peters-zwick", "peters-high-e"]) {
    const one: any = await lib.run("get_claims", { id });
    assert.equal(one.data.library_formula.id, "peters-eccentric-inspiral-time");
  }
  // a record that states no audits and is named by no audit gets none, whatever its name shares with one
  const renamed = await fixtureRecord("kepler");
  renamed.title = "Peters Mandel Colebrook Swamee Jain Voigt";
  site.overrides.set("formulas/kepler.json", JSON.stringify(renamed));
  lib.store.clear();
  assert.deepEqual(((await lib.run("get_claims", { id: "kepler" })) as any).data.claims, []);
});

test("an older site without claim files: links come from explicit fields only, and there are no guesses", async () => {
  const { lib, site } = fixtureLibrary({ shards: false });
  const plain: any = await lib.run("get_claims", { id: "colebrook-friction-factor" });
  assert.equal(plain.data.count, 8);                                 // the record's own audited_everyday_formulas
  const stripped = await fixtureRecord("colebrook-friction-factor");
  delete stripped.audited_everyday_formulas;
  site.overrides.set("formulas/colebrook-friction-factor.json", JSON.stringify(stripped));
  lib.store.clear();
  const none: any = await lib.run("get_claims", { id: "colebrook-friction-factor" });
  assert.deepEqual(none.data.claims, []);                            // published-claims.json names no formula: nothing is inferred
  assert.equal(((await lib.run("get_claims", {})) as any).data.count, 4);
  assert.equal(((await lib.run("get_claims", { id: "cooper-jacob" })) as any).data.claim.id, "cooper-jacob");
});

test("search through the site's index files: small fetches only, the record's own status", async () => {
  const { lib, site } = fixtureLibrary();
  const run = async (args: any) => {
    const before = site.requests.length;
    const r: any = await lib.run("search_formulas", args);
    return { r, fetched: site.requests.slice(before) };
  };
  const first = await run({ query: "hall factor", limit: 3 });
  assert.equal(first.r.data.results[0].id, "hall-factor");
  assert.equal(first.r.data.results[0].accuracy.basis, "record");
  assert.equal(first.r.data.index, "site index files");
  assert.ok(first.fetched.length <= 12, `cold search used ${first.fetched.length} fetches`);
  assert.equal((await run({ query: "hall factor", limit: 3 })).fetched.length, 0);            // warm: all from memory
  const reported = await run({ query: "rectangular matrix multiplication exponent", limit: 2 });
  assert.equal(reported.r.data.results[0].accuracy.status, "reported");
  assert.equal(reported.r.data.results[0].accuracy.text, null);
  const byStatus = await run({ status: "reported", limit: 10 });
  assert.ok(byStatus.r.data.results.length >= 1 && byStatus.r.data.results.every((h: any) => h.accuracy.status === "reported"));
  assert.ok(byStatus.fetched.length < 50, `status search used ${byStatus.fetched.length} fetches`);
  const wordsAndStatus = await run({ query: "hall factor", status: "proven" });
  assert.deepEqual(wordsAndStatus.r.data.results.map((h: any) => h.id), ["hall-factor"]);
  assert.match(wordsAndStatus.r.data.status_note, /applied to the \d+ best matches/);
  const cold = fixtureLibrary();
  await cold.lib.run("search_formulas", { query: "thermal conductivity friction factor pipe flow", status: "exact", symbol: "Re" });
  assert.ok(cold.site.requests.length <= 40, `words + symbol + status, cold: ${cold.site.requests.length} fetches`);
  const fieldAndStatus = await run({ field: "fluids", status: "exact", limit: 3 });
  assert.ok(fieldAndStatus.r.data.results.every((h: any) => h.accuracy.status === "exact" && h.fields.includes("fluids")));
  assert.equal((await run({ query: "friction", limit: 50 })).r.error.code, "invalid_input");     // the schema states the real maximum
  const big = await run({ query: "friction", limit: 10 });
  assert.equal(big.r.data.results.length, 10);
  assert.ok(big.r.data.more === true && big.r.data.next_offset === 10 && big.r.data.total > 15);     // never a silent cut
  const pageOne = await run({ query: "friction", limit: 5 }), pageTwo = await run({ query: "friction", limit: 5, offset: pageOne.r.data.next_offset });
  assert.deepEqual([...pageOne.r.data.results, ...pageTwo.r.data.results].map((h: any) => h.id), big.r.data.results.slice(0, 10).map((h: any) => h.id));
  const narrow = await run({ status: "exact" });
  assert.ok(narrow.r.data.results.length <= 8 && narrow.r.data.more === true && /at most 8/.test(narrow.r.data.limit_note));
  assert.equal((await run({ field: "no such field" })).r.data.count, 0);
  const symbol = await run({ query: "r_H" });
  assert.equal(symbol.r.data.results[0].matched_symbol, "r_H");
  // nothing large is ever downloaded on this path
  for (const args of [["get_formula", { id: "hall-factor" }], ["get_accuracy", { id: "hall-factor" }], ["cite_formula", { id: "hall-factor" }],
    ["related_formulas", { id: "hall-factor" }], ["get_claims", {}], ["get_claims", { id: "cooper-jacob" }], ["get_claims", { id: "colebrook-friction-factor" }],
    ["evaluate_formula", { id: "hall-factor", inputs: { S: 1e-4 } }]] as const) {
    assert.equal(((await lib.run(args[0], args[1])) as any).ok, true, args[0]);
  }
  const large = site.requests.filter((p) => /catalog\.json|published-claims\.json|graph\.json|all\.json|compact\.json|manifest\.json/.test(p));
  assert.deepEqual(large, []);
});

test("the claims index is read in both shapes: one file with a claims map, or a file that lists its parts", async () => {
  // the live shape: parts
  const { lib, site } = fixtureLibrary();
  const split: any = await lib.run("get_claims", {});
  assert.equal(split.data.count, 142);
  assert.ok(site.requests.includes("claims/index.1.json") && site.requests.includes("claims/index.5.json"));
  // the earlier shape: everything in claims/index.json, and no word index
  const old = fixtureLibrary();
  const whole: Record<string, any> = {};
  for (const n of [1, 2, 3, 4, 5]) Object.assign(whole, JSON.parse(readFileSync(`${SITE}claims/index.${n}.json`, "utf8")).claims);
  old.site.overrides.set("claims/index.json", JSON.stringify({ about: "old shape", count: 142, claims: whole }));
  old.site.overrides.set("claims/words.json", null);
  const unsplit: any = await old.lib.run("get_claims", {});
  assert.equal(unsplit.data.count, 142);
  assert.deepEqual(unsplit.data.claims.map((c: any) => c.id), split.data.claims.map((c: any) => c.id));
  assert.ok(!old.site.requests.some((p) => /claims\/index\.\d/.test(p)));
  const ranked: any = await old.lib.run("get_claims", { query: "Swamee Jain" });      // no word index: names are ranked here
  assert.equal(ranked.data.claims[0].id, "colebrook-swamee-jain");
  assert.ok(!("index" in ranked.data));
  assert.equal(((await old.lib.run("get_claims", { id: "colebrook-swamee-jain" })) as any).data.summary.label, "too optimistic");
});

test("claim search costs a handful of small fetches, and absolute errors keep the site's own wording", async () => {
  for (const [query, most] of [["abramowitz", 5], ["abramowitz stegun 26.2.16", 6], ["wheeler coil", 6], ["qqzzx", 3]] as const) {
    const { lib, site } = fixtureLibrary();
    const r: any = await lib.run("get_claims", { query });
    assert.equal(r.ok, true);
    assert.ok(site.requests.length <= most, `${query}: ${site.requests.length} fetches (${site.requests.join(" ")})`);
    assert.ok(!site.requests.includes("published-claims.json"));
    for (const c of r.data.claims) {
      const text = String(c.results[0].proven_worst_error);
      if (c.error_kind === "absolute") assert.ok(text.includes("(absolute error)") && !text.includes("%"), `${c.id}: ${text}`);
      if (c.error_kind === "relative") assert.ok(text.includes("%"), `${c.id}: ${text}`);
      assert.equal("label" in c, c.kind !== "certified constant", c.id);
    }
  }
  const { lib } = fixtureLibrary();
  const constant: any = await lib.run("get_claims", { id: "randles-sevcik-peak" });
  assert.ok(!("label" in constant.data.summary) && !("error_kind" in constant.data.summary));
  assert.equal(constant.data.summary.kind, "certified constant");
});

test("statements of mathematics: the site's wording is kept, and only its 'proven' level counts as proven", async () => {
  const base = await fixtureRecord("kepler");
  const make = (status: string, level: string) => ({ ...base, kind: "identity", statement: { parts: {}, domain: {}, constraints: [], source: "x" },
    status: { level, summary: "Both sides agree on the stated domain.", not_checked: ["behaviour at the boundary"] },
    accuracy: { status, value: null, level, unit: "relative fraction", percent_text: null, range: null } });
  const proven = accuracyOf(make("proven identity", "proven"), null);
  assert.equal(proven.status, "proven");
  assert.equal(proven.value, null);
  assert.equal(proven.quote, "proven identity: Both sides agree on the stated domain.");
  assert.deepEqual((proven.statement as any).not_checked, ["behaviour at the boundary"]);
  assert.equal(accuracyOf(make("proven in part", "proven in part"), null).status, "proven-in-part");
  assert.equal(accuracyOf(make("checked, not a proof", "checked"), null).status, "checked");
  assert.equal(accuracyOf(make("proven identity", "checked"), null).status, "checked");       // the level decides, not the wording
  for (const [text, want] of [["proven identity", "proven"], ["proven inequality", "proven"], ["proven in part", "proven-in-part"], ["checked, not a proof", "checked"]] as const) {
    assert.equal(normaliseStatus(text), want);
  }
});

test("search with the site's word lists: every word must be listed, and near matches are never results", async () => {
  for (const query of ["Black-Scholes option price", "zzqxv nonexistent formula", "Colebrook zzqxv", "Colbrook friction factor", "of the"]) {
    const { lib, site } = fixtureLibrary();
    const r: any = await lib.run("search_formulas", { query });
    assert.equal(r.ok, true);
    assert.deepEqual(r.data.results, [], query);
    assert.equal(r.data.total, 0);
    assert.match(r.data.note, /^Not in the Stoodfast library/);
    assert.ok(site.requests.length <= 20, `${query}: ${site.requests.length} fetches`);
    for (const n of r.data.near_matches ?? []) {
      assert.ok(n.coverage >= 0.5 && n.coverage < 1 && n.missing_words.length > 0, `${query}: ${JSON.stringify(n)}`);
    }
  }
  const { lib } = fixtureLibrary();
  const found: any = await lib.run("search_formulas", { query: "Colebrook friction factor" });
  assert.ok(found.data.results.length >= 1 && found.data.results.every((h: any) => h.coverage === 1));
  assert.ok(!("near_matches" in found.data) && !("note" in found.data));
  const filtered: any = await lib.run("search_formulas", { query: "Colebrook zzqxv", field: "fluids" });
  assert.deepEqual(filtered.data.results, []);
  const long: any = await lib.run("search_formulas", { query: "colebrook friction factor turbulent pipe flow rough smooth transition reynolds" });
  assert.equal(long.data.words_not_checked.length, 2);
});
