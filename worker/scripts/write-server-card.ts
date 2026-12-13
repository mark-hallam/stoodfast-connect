// Write the server card files for the site (listings/well-known/) from the same function the Worker serves.
//   node scripts/write-server-card.ts [origin]        default origin: https://mcp.stoodfast.com
import { mkdirSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { serverCard } from "../src/handler.ts";

const origin = (process.argv[2] ?? "https://mcp.stoodfast.com").replace(/\/+$/, "");
const out = fileURLToPath(new URL("../../listings/well-known/", import.meta.url));
mkdirSync(out + "mcp", { recursive: true });
const body = JSON.stringify(serverCard(origin), null, 2) + "\n";
writeFileSync(out + "mcp.json", body);
writeFileSync(out + "mcp/server-card.json", body);
console.log(`wrote listings/well-known/mcp.json and mcp/server-card.json for ${origin}`);
