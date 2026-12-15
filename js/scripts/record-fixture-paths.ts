// Which site files do the tests need? Run every conformance case (and the extra queries the
// tests use) against the live site with a recording fetch, and print the paths asked for.
// scripts/build_fixtures.py uses the list to cut spec/fixtures/site out of the site.
//   node js/scripts/record-fixture-paths.ts > /tmp/paths.json
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { Library } from "../src/actions.ts";

const root = fileURLToPath(new URL("../../", import.meta.url));
const cases: any[] = JSON.parse(readFileSync(root + "spec/conformance.json", "utf8")).cases;
const found = new Set<string>(), missing = new Set<string>();
const recording = (async (input: any, init: any) => {
  const path = new URL(String(input)).pathname.replace(/^\//, "");
  const response = await fetch(input, init);
  (response.status === 200 ? found : missing).add(path);
  return response;
}) as typeof fetch;
const lib = new Library({ fetch: recording, evalTimeLimitMs: 5000 });
const extra: [string, any][] = [
  ["search_formulas", { query: "hall factor" }], ["search_formulas", { query: "r_H" }], ["search_formulas", { symbol: "ZT" }],
  ["search_formulas", { query: "friction", field: "fluids", limit: 3 }], ["search_formulas", { query: "kepler", limit: 3 }],
  ["search_formulas", { query: "hall zzqx", limit: 3 }], ["search_formulas", { status: "reported", limit: 10 }],
  ["search_formulas", { field: "Acoustics", limit: 2 }], ["search_formulas", { quantity: "friction factor", limit: 3 }],
  ["get_formula", { id: "hall-factor", detail: "full" }], ["get_accuracy", { id: "kepler" }], ["get_claims", { id: "cooper-jacob" }],
  ["get_claims", { id: "peters-mandel" }], ["get_claims", { id: "peters-zwick" }], ["get_claims", { id: "peters-high-e" }], ["get_claims", { id: "peters-bare-rule" }],
  ["get_claims", { id: "peters-eccentric-inspiral-time" }], ["get_claims", { id: "bradt-peters-reaction-cross-section" }], ["get_claims", { id: "colebrook-haaland" }],
  ["get_claims", { id: "voigt-olivero-longbothum" }], ["get_claims", { id: "as-26-2-16-normal-cdf" }], ["get_claims", { id: "randles-sevcik-peak" }],
  ["get_claims", { id: "colebrook-friction-factor", detail: "full" }], ["get_claims", { id: "marko-siggia-wormlike-chain-force" }], ["get_accuracy", { id: "marko-siggia-wormlike-chain-force" }],
  ["get_accuracy", { id: "sutherland-gas-viscosity" }], ["search_formulas", { query: "Sutherland viscosity" }], ["get_claims", { id: "haaland-friction-factor", detail: "full" }], ["get_claims", { query: "wheeler coil" }], ["get_accuracy", { id: "normal-tail-probability" }],
  ["evaluate_formula", { id: "colebrook-friction-factor", inputs: { Re: 1e5, r: 1e-4 } }],
  ["evaluate_formula", { id: "debye-heat-capacity", inputs: { T: 2, Theta: 100 } }], ["evaluate_formula", { id: "hall-factor", inputs: { eta: 5 } }],
  ["get_formula", { id: "seebeck-mass" }], ["get_formula", { id: "haaland-friction-factor" }], ["get_formula", { id: "metals-lattice" }],
  ["get_formula", { id: "thermocouple-radiation-error" }], ["get_formula", { id: "cylindrical-cavity-tm010-frequency" }],
];
for (const c of cases) await lib.run(c.action, c.args);
for (const [action, args] of extra) await lib.run(action, args);
for (const path of ["llms.txt", "stoodfast.json", "formulas/lookup.json", "formulas/graph.json", "formulas/pure/hall-factor.json", "formulas/pure/kepler.json"]) {
  await lib.store.tryRead(path);
}
console.log(JSON.stringify({ found: [...found].sort(), missing: [...missing].sort() }, null, 1));
