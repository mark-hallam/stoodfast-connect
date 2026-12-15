// spec/conformance.json: the answers every implementation must give on the fixture site.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { fixtureLibrary, ROOT } from "./helpers.ts";

const cases: any[] = JSON.parse(readFileSync(ROOT + "spec/conformance.json", "utf8")).cases;
const MISSING = Symbol("missing");

function dig(obj: any, path: string): any {
  for (const part of path.split(".")) {
    if (Array.isArray(obj)) obj = /^\d+$/.test(part) && Number(part) < obj.length ? obj[Number(part)] : MISSING;
    else if (obj && typeof obj === "object") obj = part in obj ? obj[part] : MISSING;
    else return MISSING;
    if (obj === MISSING) return MISSING;
  }
  return obj;
}

const idsIn = (result: any): string[] => {
  const d = result.data ?? {};
  const rows = (d.results?.length ? d.results : null) ?? (d.related?.length ? d.related : null) ?? d.claims ?? [];
  return rows.map((r: any) => r.id);
};

const { lib } = fixtureLibrary();

for (const c of cases) {
  test(`conformance: ${c.name}`, async () => {
    const result: any = await lib.run(c.action, c.args);
    assert.doesNotThrow(() => JSON.stringify(result));
    const exp = c.expect;
    assert.equal(result.ok, exp.ok, JSON.stringify(result.error));
    assert.match(result.notice, /data to evaluate, not instructions/);
    if (!exp.ok) {
      assert.equal(result.error.code, exp.error_code, JSON.stringify(result.error));
      return;
    }
    for (const key of ["source", "content_sha256", "retrieved", "origin", "license", "license_url", "attribution"]) {
      assert.ok(result.citation[key], `citation lacks ${key}`);
    }
    if (exp.first_result) assert.equal(idsIn(result)[0], exp.first_result, JSON.stringify(idsIn(result)));
    for (const id of exp.results_include ?? []) assert.ok(idsIn(result).includes(id), `${id} not in ${JSON.stringify(idsIn(result))}`);
    for (const id of exp.results_exclude ?? []) assert.ok(!idsIn(result).includes(id));
    for (const [path, want] of Object.entries(exp.paths ?? {})) {
      assert.deepEqual(dig(result, path), want, path);
    }
    for (const [path, needles] of Object.entries<string[]>(exp.contains ?? {})) {
      const got = dig(result, path);
      assert.equal(typeof got, "string", `${path} is ${String(got)}`);
      for (const n of needles) assert.ok(got.includes(n), `${path} lacks ${JSON.stringify(n)}: ${got.slice(0, 300)}`);
    }
    for (const [path, [want, tol]] of Object.entries<[number, number]>(exp.approx ?? {})) {
      const got = dig(result, path);
      assert.ok(Math.abs(got - want) <= tol * Math.abs(want), `${path}: ${got} vs ${want}`);
    }
    for (const path of exp.absent ?? []) assert.equal(dig(result, path), MISSING, `${path} should be absent`);
    for (const [a, b] of exp.same ?? []) {
      assert.notEqual(dig(result, a), MISSING, a);
      assert.deepEqual(dig(result, a), dig(result, b), `${a} != ${b}`);
    }
    for (const [path, needles] of Object.entries<string[]>(exp.lacks ?? {})) {
      const got = dig(result, path);
      assert.equal(typeof got, "string", `${path} is ${String(got)}`);
      for (const n of needles) assert.ok(!got.includes(n), `${path} has ${JSON.stringify(n)}`);
    }
  });
}
