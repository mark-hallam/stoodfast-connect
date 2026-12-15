// spec/conformance.json: the answers every implementation must give on the fixture site.
import { test } from "node:test";
import { cases, checkCase } from "./conformance-check.ts";
import { fixtureLibrary } from "./helpers.ts";

const { lib } = fixtureLibrary();
const { lib: asWritten } = fixtureLibrary({ asWritten: true });     // the same site with the status wording "exact as written"
const shapes: Record<string, typeof lib> = Object.fromEntries((["exact-inputs", "float-inputs"] as const).map((shape) => [shape, fixtureLibrary({ shape }).lib]));

for (const c of cases) {
  if (c.needs === "arb") continue;                                 // for a calculator with ball arithmetic (Python; the Worker: worker/test/proven.test.ts)
  test(`conformance: ${c.name}`, async () => {
    const result: any = await (c.site === "exact-as-written" ? asWritten : shapes[c.site] ?? lib).run(c.action, c.args);
    checkCase(result, c.expect_wide ?? c.expect_double ?? c.expect);   // this package: double precision, then decimal arithmetic
  });
}
