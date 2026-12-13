# Where to host the HTTP connector

The connector in `worker/` is one stateless function: it answers MCP (Streamable HTTP) and plain JSON requests by
reading the public files of stoodfast.com, which it caches. It needs no database, no secret and no storage. Any
host that runs a `fetch` handler can run it. Prices and limits below change: **check current pricing** on each
provider's site before deciding.

## Recommendation

**Cloudflare Workers**, starting on the free plan to prove it works, and moving to the paid Workers plan before
the connector is listed in public directories.

First principles: the connector is a cache in front of static files, so what matters is that it is close to every
caller, wakes instantly, and costs nothing when idle. An edge function fits that exactly; a container or a virtual
machine would be paying for a computer that mostly waits. Long term, staying on standard `fetch` code (as this is)
keeps the choice reversible: the same handler runs on the other edge hosts below with a few lines of glue.

The one real limit to know about: building the search index the first time a fresh instance is asked to search
takes about 60 to 140 ms of processor time on a laptop (measured on the full library; later searches take 1 to
2 ms). Cloudflare's free plan allows a small processor-time budget per request (10 ms at the time of writing:
check the current limit), so a first search on a cold instance can be cut off there. The paid plan's budget is far
larger and removes the concern. Lookups by id (`get_formula`, `get_accuracy`, `cite_formula`) are cheap on both.

## Options

| Host | Fit | Cost | Notes |
| --- | --- | --- | --- |
| **Cloudflare Workers, free plan** | Good for trials | Free; daily request allowance (check current pricing) | Tight processor-time budget per request: a cold first search may fail. No card needed. |
| **Cloudflare Workers, paid plan** | Best | Small monthly base fee plus usage (check current pricing) | Larger processor-time budget, edge cache, custom domain `mcp.stoodfast.com` if the domain's DNS is on Cloudflare. |
| Deno Deploy | Good | Free tier, then usage (check current pricing) | Runs the same `fetch` handler; needs a 10-line entry file instead of `worker/src/index.ts`. |
| Vercel Functions (edge runtime) | Good | Free hobby tier, then per seat and usage (check current pricing) | Same handler behind a route file. Hobby tier is for non-commercial use. |
| Netlify Edge Functions | Good | Free tier, then usage (check current pricing) | Same handler; Deno-based. |
| Fly.io or Render (a small always-on Node process) | Works | A small machine per month (check current pricing) | No processor-time limit, one region unless you pay for more. You keep a server running. |
| AWS Lambda with a function URL | Works | Free allowance, then per request (check current pricing) | Cold starts of a few hundred milliseconds; more set-up. |
| Self-hosted (`uvx stoodfast-mcp` only) | For local use | Free | No hosted endpoint at all: each user runs the stdio server. Already works today. |

## Cloudflare Workers: exact steps

The owner does these; they need a Cloudflare account (free to create).

1. Create the account at cloudflare.com and sign in.
2. In a terminal, from the repository:

   ```text
   cd worker
   npm install
   npx wrangler login
   npx wrangler deploy
   ```

   `wrangler login` opens the browser to approve access. `wrangler deploy` prints the address, of the form
   `https://stoodfast-connector.<your-subdomain>.workers.dev`.
3. Check it:

   ```text
   curl https://stoodfast-connector.<your-subdomain>.workers.dev/health
   curl "https://stoodfast-connector.<your-subdomain>.workers.dev/v1/get_accuracy?id=hall-factor"
   python worker/test/live_mcp_client.py https://stoodfast-connector.<your-subdomain>.workers.dev/mcp
   ```

   The last command drives all seven tools with the official MCP client in both protocol versions and prints
   `"ok": true`.
4. Decide the public address.
   - **`mcp.stoodfast.com`** (recommended: the name outlives any host). The domain's DNS must be managed by
     Cloudflare. Add the domain to Cloudflare, switch the nameservers at the registrar, keep the existing records
     that point the site to GitHub Pages, then uncomment the `[[routes]]` block in `worker/wrangler.toml` and run
     `npx wrangler deploy` again.
   - **The `workers.dev` address.** No DNS change. Replace `https://mcp.stoodfast.com` in
     `listings/mcp-registry/server.json`, `openapi/build_openapi.py` (the `servers` entry) and regenerate the
     server card (`npm run server-card -- <address>` in `worker/`).
5. Move to the paid Workers plan in the dashboard before listing the connector publicly (see the limit above).
6. Optional, in the Cloudflare dashboard: a rate limiting rule on `/mcp` and `/v1/*` (for example a few hundred
   requests per minute per address), and a health check on `/health`.

Settings live in `worker/wrangler.toml`: where the data is read from, how long files are cached (10 minutes, the
site's own setting) and the time allowed for one calculation. There are no secrets to set. Request logging is off
to match the privacy statement.

## Running it elsewhere

`worker/src/handler.ts` exports `createHandler(options)`, which returns `(request: Request) => Promise<Response>`.
On Deno Deploy that is `Deno.serve(createHandler({}))`; on Node 20+ wrap it with any `fetch`-style adapter. Nothing
in it is specific to Cloudflare; only `worker/src/index.ts` is.
