# Where to host the HTTP connector

The connector in `worker/` is one stateless function: it answers MCP (Streamable HTTP) and plain JSON requests by
reading small public files of stoodfast.com, which it caches. It needs no database, no secret and no storage.

## Decision taken: Cloudflare Workers, free plan, at `https://mcp.stoodfast.com`

No paid service. The connector is served at `https://mcp.stoodfast.com`, an address the project owns, so the
host can change later without the address changing. For that, the DNS of stoodfast.com is hosted at Cloudflare
(free plan); the website's own records are DNS only and still point straight at its static host. The account's
`workers.dev` address is switched off (`workers_dev = false`), so there is one public address.

First principles: the connector is a cache in front of static files, so what matters is that it is close to every
caller, wakes instantly and costs nothing when idle. An edge function fits that exactly; a container or a virtual
machine would be a computer that mostly waits. The code is a standard `fetch` handler, so the choice stays
reversible: the same handler runs on the other hosts listed at the end with a few lines of glue.

## The free plan's limits, and how the connector fits them

Limits as Cloudflare documents them in December 2026 (check the current figures:
https://developers.cloudflare.com/workers/platform/limits/):

| Limit (Workers Free) | Value | What the connector uses |
| --- | --- | --- |
| Requests | 100,000 per day | one per tool call |
| Processor (CPU) time per request | 10 ms; an isolate is allowed to run over it now and then, not regularly | measured below |
| Outgoing requests (subrequests) per request | 50 | at most 39 measured; a test fails above 45 |
| Simultaneous outgoing connections | 6 | more are queued by the runtime, not refused |

CPU time is time spent running code. Waiting for stoodfast.com does not count.

How it was made to fit:

- **No index is built in the Worker and no large file is read.** Search uses the site's own small index files
  (names, words, symbols, fields, title lists: each under 15 kB or split into parts under 15 kB). The catalogue
  (940 kB), the graph and `published-claims.json` are never fetched on this path; a test asserts it.
- **Nothing is parsed or hashed unless it is used.** A search result shows a title, what the formula computes and
  its accuracy status; those few lines are cut out of the record and parsed on their own, not the whole record.
  A file's SHA-256 is computed only when the file is cited.
- **Every file is kept in memory for ten minutes** (the site's own cache time), so repeat requests fetch nothing.
- **Calculations have a step budget** (`EVAL_MAX_STEPS = 5000`, about 1 ms). On Workers the clock does not advance
  while code runs, so a time limit cannot stop a long calculation; a count of steps can. A formula that needs more
  is answered with `timeout` and a message pointing to the Python package, instead of being cut off by the host.

### Measured processor time per request

Measured with `worker/scripts/measure-cpu.ts` on a laptop (Apple silicon, Node 25): processor time of the
JavaScript thread around one request, with upstream answers served from memory. "Cold" is a fresh process: code
not yet optimised and every cache empty, as in a new isolate. The local Workers runtime (`wrangler dev`) reports
elapsed time only, not processor time, so these are Node figures for the same code; Cloudflare's processors may be
slower, so read them with a margin.

| Request | Upstream fetches (cold) | Cold: median / highest of 7 runs (ms) | Warm (ms) |
| --- | --- | --- | --- |
| MCP initialize | 0 | 1.3 / 1.5 | 0.09 |
| MCP tools/list | 0 | 1.4 / 3.1 | 0.15 |
| search: two words, 10 results | 17 | 6.2 / 8.1 | 0.67 |
| search: four words, 15 results (the most returned) | 25 | 7.0 / 10.4 | 0.90 |
| search: by symbol | 4 | 4.0 / 4.8 | 0.20 |
| search: field + status | 17 | 6.3 / 7.4 | 0.48 |
| search: status only (reads the title lists) | 39 | 8.2 / 8.4 | 0.57 |
| search: words + status | 19 | 6.1 / 6.9 | 0.63 |
| get_formula, summary | 1 | 3.6 / 3.9 | 0.48 |
| get_formula, full, the largest record (63 kB) | 1 | 4.5 / 5.1 | 1.41 |
| get_accuracy, with linked audits | 1 | 3.1 / 3.7 | 0.24 |
| get_claims, list | 1 | 2.9 / 4.1 | 0.46 |
| get_claims, one audit | 2 | 3.5 / 3.8 | 0.24 |
| cite_formula | 1 | 3.5 / 4.1 | 0.23 |
| related_formulas | 1 | 3.1 / 3.7 | 0.26 |
| evaluate: closed form | 1 | 7.1 / 8.4 | 0.66 |
| evaluate: root finding | 1 | 5.9 / 8.1 | 0.37 |
| evaluate: an integral over the step budget (refused with a message) | 1 | 7.1 / 7.4 | 1.24 |
| GET /v1/search_formulas | 7 | 4.5 / 4.6 | 0.14 |
| GET /.well-known/mcp.json | 0 | 0.8 / 1.1 | 0.09 |

What this says, plainly:

- **Warm requests use 0.1 to 1.4 ms: far inside the 10 ms limit**, with room for a processor several times slower.
- **The first request a new isolate serves costs 1 to 8 ms here** (10.4 ms at the highest, for a 15-result search),
  because its code runs unoptimised and its caches are empty. On a slower processor the heavier first requests (a
  search, a calculation) can pass 10 ms. Cloudflare allows an isolate to run over now and then; if it does cut one
  off, the caller gets Cloudflare's error 1102 and a retry reaches a warm isolate. This cannot be removed entirely
  on the free plan: it is the cost of code running for the first time.
- **What is given up on the free plan:** a calculation that needs more than 5,000 steps is refused with a clear
  message (1,034 of the library's 1,377 pure forms are computed within that budget; the Python package computes
  the rest). A search returns at most 15 results per request (8 with a status filter), with `offset` for more. A
  status filter combined with words is applied to the 12 best matches and says so.

To repeat the measurement:

```text
cd worker
node scripts/measure-cpu.ts record /tmp/upstream.json      # once, needs the network
node scripts/measure-cpu.ts run /tmp/upstream.json
```

After deploying, the real figures are in the Cloudflare dashboard (Workers, the Worker, Metrics, CPU time), and
`npx wrangler tail` shows `exceededCpu` outcomes if any occur. If they do occur regularly, lower the search page
size (`SHARD_PAGE_MAX` in `js/src/actions.ts`) before anything else.

## Exact steps

The Cloudflare account exists and wrangler is signed in. Deploying is the coordinator's step, after the owner
confirms the channel.

```text
cd worker
npm install
npx wrangler whoami                 # confirms the account that will own the Worker
npx wrangler deploy                 # serves https://mcp.stoodfast.com (custom domain in wrangler.toml)
```

Then:

```text
ADDRESS=https://mcp.stoodfast.com
curl "$ADDRESS/health"
curl "$ADDRESS/v1/get_accuracy?id=hall-factor"
python worker/test/live_mcp_client.py "$ADDRESS/mcp"      # all seven tools, official MCP client, both protocol versions
python scripts/set_connector_url.py "$ADDRESS"            # writes the address into every file that names it
git commit -am "Connector address"
```

`set_connector_url.py` rewrites the registry manifest, the listing texts, the OpenAPI document of the hosted API
and the server cards (`listings/well-known/`, `site-files/.well-known/`). Until it is run those files carry the
placeholder `https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev`, in capitals so it cannot be mistaken for a
working address.

Settings are in `worker/wrangler.toml`: where the data is read from, how long files are cached, the step budget.
There are no secrets. Request logging is off, to match the privacy statement.

Optional, in the Cloudflare dashboard (free): a rate limiting rule on `/mcp` and `/v1/*`, and a notification when
the daily request allowance is nearly used.

## If the free plan stops being enough

| Sign | Next step | Cost |
| --- | --- | --- |
| Regular `exceededCpu` on first requests, or the daily allowance is reached | Workers Paid: 5 minutes of CPU per request allowed, raise `EVAL_MAX_STEPS` | a monthly base fee plus usage (check current pricing) |
| A shorter, permanent name is wanted | Custom domain `mcp.stoodfast.com`: needs the domain's DNS on Cloudflare; uncomment `[[routes]]` in `wrangler.toml` | none beyond the DNS move |
| Leaving Cloudflare | `worker/src/handler.ts` exports `createHandler(options)`, a plain `(Request) => Promise<Response>`: Deno Deploy (`Deno.serve(createHandler({}))`), Vercel or Netlify edge functions, or any Node 20+ server | each has a free tier (check current pricing) |
| No hosting at all | `uvx stoodfast-mcp` and `npx -y @stoodfast/mcp` run on the user's own machine | none |
