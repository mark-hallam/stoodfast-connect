// Write the server card files for the site (listings/well-known/) from the same function the Worker serves.
//   node scripts/write-server-card.ts [origin] [folder]
// Normally run through scripts/set_connector_url.py, which keeps every file that names the address in step.
import { mkdirSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { serverCard } from "../src/handler.ts";

const origin = (process.argv[2] ?? "https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev").replace(/\/+$/, "");
const out = (process.argv[3] ?? fileURLToPath(new URL("../../listings/well-known", import.meta.url))).replace(/\/+$/, "") + "/";
mkdirSync(out + "mcp", { recursive: true });
const body = JSON.stringify(serverCard(origin), null, 2) + "\n";
writeFileSync(out + "mcp.json", body);
writeFileSync(out + "mcp/server-card.json", body);
console.log(`wrote mcp.json and mcp/server-card.json for ${origin} in ${out}`);
