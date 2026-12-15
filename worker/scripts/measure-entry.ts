// The Worker as it is, for measuring on Cloudflare's own hardware: the same code, with two more headers on each answer
// (which request of its isolate this was, and the fuel its proof spent). Deployed only under a separate name, for as
// long as a measurement takes: see measure-live.ts. Never part of the public connector.
import worker, { proverInUse } from "../src/index.ts";

let served = 0;
const isolate = () => (name ??= crypto.randomUUID().slice(0, 8));
let name: string | undefined;

export default {
  async fetch(request: Request, env: never): Promise<Response> {
    const n = ++served, starts = proverInUse()?.engine.starts ?? 0;
    const response = await worker.fetch(request, env);
    const out = new Response(response.body, response);
    out.headers.set("x-isolate", isolate());
    out.headers.set("x-isolate-request", String(n));
    out.headers.set("x-engine-starts", `${starts}-${proverInUse()?.engine.starts ?? 0}`);
    return out;
  },
};
