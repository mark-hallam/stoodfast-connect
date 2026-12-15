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
- **Audits are found through the site's small files too.** The claims index is split into parts under 15 kB and
  `claims/words.json` finds an audit by the words of its name; only the parts whose range can hold a word or an
  audit id are read.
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
| MCP initialize | 0 | 2.6 / 3.9 | 0.08 |
| MCP tools/list | 0 | 2.5 / 3.2 | 0.09 |
| search: two words | 8 | 6.7 / 7.2 | 0.37 |
| search: four words, up to 15 results (the most returned) | 14 | 7.6 / 12.1 | 0.58 |
| search: by symbol | 4 | 6.7 / 7.9 | 0.16 |
| search: field + status | 17 | 7.2 / 8.5 | 0.60 |
| search: status only (reads the title lists) | 39 | 9.9 / 13.4 | 0.62 |
| search: words + status | 19 | 9.4 / 10.9 | 0.65 |
| get_formula, summary | 1 | 5.4 / 7.0 | 0.43 |
| get_formula, full | 1 | 5.4 / 6.1 | 0.91 |
| get_accuracy, with linked audits | 1 | 5.5 / 6.0 | 0.39 |
| get_claims, list (all 142 audits: the index and its five parts) | 6 | 6.5 / 7.9 | 0.98 |
| get_claims, one audit | 1 | 4.8 / 6.0 | 0.26 |
| get_claims, one audit with an absolute error | 1 | 5.4 / 5.9 | 0.18 |
| get_claims, search: one handbook word (30 audits found) | 4 | 6.7 / 7.5 | 0.42 |
| get_claims, search: three words ("abramowitz stegun 26.2.16") | 5 | 6.5 / 9.3 | 0.28 |
| get_claims, search: six words spread over every part (the most fetches) | 9 | 6.8 / 9.8 | 0.31 |
| get_claims, search: nothing found | 3 | 6.4 / 8.4 | 0.20 |
| get_claims, search: one word matches no audit (no results, near matches) | 5 | 6.5 / 6.7 | 0.29 |
| get_claims, a formula with 8 audits | 5 | 6.1 / 7.7 | 0.46 |
| get_claims, a formula with 8 audits, detail=full (164 kB answer) | 13 | 10.1 / 12.5 | 1.99 |
| GET /v1/get_claims?query=abramowitz | 4 | 5.9 / 8.3 | 0.29 |
| search: not in the library (four words, empty result) | 7 | 6.0 / 8.3 | 0.15 |
| search: one word misspelt (empty result, near matches) | 14 | 8.2 / 8.8 | 0.52 |
| search: eight words (the most looked up) | 20 | 8.8 / 10.2 | 0.61 |
| cite_formula | 1 | 5.6 / 7.0 | 0.20 |
| related_formulas | 1 | 4.5 / 5.6 | 0.21 |
| evaluate: closed form (value, three stability runs, five test points) | 1 | 9.5 / 12.1 | 0.74 |
| evaluate: root finding | 1 | 7.9 / 11.0 | 0.58 |
| evaluate: a value below double-precision range (refused with a message) | 1 | 6.9 / 7.4 | 0.31 |
| evaluate: a value beyond double-precision range (refused with a message) | 1 | 6.6 / 8.0 | 0.39 |
| evaluate: digits lost to cancellation (6 digits shown) | 1 | 7.4 / 8.7 | 0.35 |
| evaluate: a formula that approximates another (note beside the value) | 1 | 7.7 / 9.1 | 0.48 |
| evaluate: an integral over the step budget (refused with a message) | 1 | 10.5 / 12.1 | 1.43 |
| evaluate: a heavier integral (refused with a message) | 1 | 9.4 / 10.8 | 1.20 |
| GET /v1/search_formulas | 7 | 7.1 / 7.4 | 0.13 |
| GET /.well-known/mcp.json | 0 | 2.1 / 2.6 | 0.09 |

What this says, plainly:

- **Warm requests use 0.1 to 2.0 ms: far inside the 10 ms limit**, with room for a processor several times slower.
- **A calculation now does more and costs about a tenth of a millisecond more when warm**: besides the value and the
  five test points, the form is run three more times to find how many digits are meaningful (0.74 ms for a closed
  form, 0.58 ms for a root). A value outside double-precision range is refused in 0.3 to 0.4 ms.
- **Finding an audit by the words of its name costs 3 to 9 small fetches** (the word index, the parts of it that can
  hold the words, the claims index and the parts that can hold the audits found) and 0.2 to 0.4 ms warm. Listing all
  142 audits reads the index and its five parts: 6 fetches. No request reads `published-claims.json` (870 kB).
- **No request makes more than 39 outgoing requests** (a search by status alone, which reads the title lists); a
  search by words makes at most 20, with eight words. The limit is 50.
- **The first request a new isolate serves costs 2 to 10.5 ms here** (13.4 ms at the highest), because its code runs
  unoptimised and its caches are empty. These figures were taken on 15 December 2026 while the laptop was doing
  other work (load average 6 to 15): the released 0.1.0 code, measured the same day, gives 2.2 to 2.9 ms for
  `MCP initialize`, against 1.3 ms when the same code was measured on a quiet machine, so read the cold column as
  about 1.8 times what a quiet machine gives. On a slower processor the heavier first requests (a search, a
  calculation, eight audits in full) can pass 10 ms. Cloudflare allows an isolate to run over now and then; if it
  does cut one off, the caller gets Cloudflare's error 1102 and a retry reaches a warm isolate. This cannot be
  removed entirely on the free plan: it is the cost of code running for the first time.
- **What is given up on the free plan:** a calculation that needs more than 5,000 steps is refused with a clear
  message (1,015 of the library's 1,379 pure forms are computed within that budget at their first test point; the
  Python package computes the rest). A search returns at most 15 results per request (8 with a status filter and no
  field, or with more than six words), and says how many match in all and where the next page starts; it looks up
  the first eight words of a query and names any it did not look up. A status filter combined with words is applied
  to the 12 best matches and says so.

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

`set_connector_url.py` rewrites the registry manifest, the listing texts, the plugin manifests, the OpenAPI document
of the hosted API and the server cards (`listings/well-known/`, `site-files/.well-known/`). It is needed only if the
address changes.

Plain `http://` requests are answered with a 308 redirect to `https://` (no data is sent over plain http), and every
`https://` answer carries `Strict-Transport-Security: max-age=31536000`. Cloudflare's "Always Use HTTPS" setting for
the domain does the same at the edge and can be switched on as well. The redirect is the Worker setting
`REQUIRE_HTTPS` (on in `wrangler.toml`); a local run switches it off, because `wrangler dev` hands the Worker an
http address: `npx wrangler dev --var REQUIRE_HTTPS:false`.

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
