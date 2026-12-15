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
| Outgoing requests (subrequests) per request | 50 | at most 41 measured; a test fails above 45 |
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

- **The decimal calculator has a work budget too, and is warmed while the Worker starts.** Where double precision
  has to refuse (a value below 2.2e-308 or beyond 1.8e308, digits lost to cancellation), a form built from
  elementary functions is evaluated in decimal arithmetic of any range (decimal.js, kept in the package): at 21 and
  31 working digits, 15 digits shown, one of the record's test points checked, and at most 800 units of work (a unit
  is about one multiplication at 40 digits). A form that needs more keeps its refusal. Code that runs for the first
  time is several times slower, so the Worker runs the decimal arithmetic once while it starts, outside any request
  (`warmUpWide` in `worker/src/index.ts`; start-up has its own limit of one second and this takes about 28 ms on
  the laptop used here). `WIDE_CALCULATOR = "off"` in `wrangler.toml` switches the decimal calculator off.

- **The proving calculator counts its own work.** Digits are proven by Arb (ball arithmetic, part of FLINT) compiled to
  WebAssembly: one file of 5.1 MB, built and licensed as [`wasm/`](wasm/) says. A Worker cannot read its own processor
  time (the clock stands still while code runs) and cannot interrupt a call into the library, so the library itself
  counts: each of its functions spends one unit of fuel when it is entered, and when the allowance is gone the proof
  stops. `PROVEN_FUEL = "200000"` is about 3 to 7 ms on Cloudflare's hardware. An integral is not begun at all; a
  precision that cannot be afforded is not begun; and of the record's test values as many are checked as fit in half of the
  allowance (at least one when the record has any, or the result is not called proven). What cannot be proven goes to the calculators
  above, with the reason.
- **After a stop the engine is put back, not restarted.** Its memory is copied once when it is ready (5 MB); putting the
  copy back takes about 0.1 ms, so one runaway request costs the next one nothing.
- **The engine is compiled once and warmed while the Worker starts.** The platform compiles the file when an isolate
  starts; the Worker then runs every kind of function once, and a few whole calculations, before the first request.
  Start-up takes about 0.2 s of processor time as Cloudflare reports it at deploy; the limit is 1 s.
- **One setting switches it off:** `PROVEN_CALCULATOR = "off"`. `/health` says which calculators are on.

### Measured on Cloudflare's hardware

Measured on 15 December 2026 with a separate Worker on the free plan, deleted afterwards: the figures are the processor
time Cloudflare itself reports for each request (`wrangler tail`), in whole milliseconds. "First request" is the first
one a new isolate serves; "later" is any request after that, the first time an isolate meets the formula included. Each
cell is the median / the highest of a few runs (3 or more first requests, 1 to 8 later ones), so read single cells as
rough and the totals below as the result.

| Kind | Formula | Answer (15 / 30 digits) | First request, 15 digits | First request, 30 digits | Later, 15 digits | Later, 30 digits |
| --- | --- | --- | --- | --- | --- | --- |
| Closed form | kepler/exact | proven | 4 / 5 | 4 / 6 | 10 / 12 | 3 / 5 |
| Closed form | hall-factor/most_exact | proven | 11 / 15 | 8 / 13 | 15 / 15 | 14 / 14 |
| Special functions | bcs-critical-field/most_exact | proven | 10 / 14 | 11 / 18 | 8 / 8 | 5 / 9 |
| Special functions | einstein-relation/exact | proven | 7 / 8 | 8 / 9 | 8 / 8 | 8 / 20 |
| Special functions | annular-fin-efficiency/exact | proven | 6 / 7 | 10 / 12 | 4 / 8 | 5 / 7 |
| Special functions | airy-disk-encircled-energy/exact | proven | 7 / 10 | 5 / 7 | 5 / 5 | 5 / 5 |
| Special functions | diode-series-resistance-current/exact | proven | 4 / 10 | 8 / 8 | 6 / 6 | 5 / 7 |
| Root search | kepler-equation-orbit-position/exact | proven | 6 / 6 | 5 / 14 | 4 / 8 | 6 / 6 |
| Finite sum | pade-delay-approximant/exact | proven | 7 / 8 | 12 / 16 | 5 / 8 | 5 / 12 |
| Cannot be proven here | harmonic-oscillator-vibrational-heat-capacity/exact | computed | 7 / 11 | 6 / 6 | 6 / 9 | 4 / 4 |
| Cannot be proven here | debye-heat-capacity/exact | refused, pointing to the Python package | 7 / 7 | 6 / 10 | 5 / 5 | 7 / 7 |
| Cannot be proven here | bcs-gap/exact | refused, pointing to the Python package | 10 / 11 | 9 / 10 | 6 / 17 | 5 / 5 |
| At or over the allowance | ideal-bose-gas-heat-capacity/exact | proven / refused, pointing to the Python package | 8 / 13 | 6 / 6 | 7 / 9 | 7 / 10 |
| At or over the allowance | bessel-function-zeros/exact | refused, pointing to the Python package | 6 / 7 | 12 / 14 | 7 / 7 | 7 / 7 |
| Leaves double-precision range | ans-5-1-decay-heat/exact | proven | 5 / 9 | 5 / 6 | 5 / 8 | 4 / 5 |
| Leaves double-precision range | blackbody/exact | proven | 3 / 7 | 4 / 6 | 4 / 4 | 5 / 5 |
| Leaves double-precision range | blackbody/most_exact | proven | 4 / 6 | 5 / 9 | 3 / 4 | 3 / 3 |
| Leaves double-precision range | faxen-lamm-sedimentation-boundary/exact | proven | 9 / 20 | 11 / 13 | 8 / 8 | 8 / 15 |
| Leaves double-precision range | gouy-chapman-potential-profile/exact | proven | 6 / 6 | 7 / 10 | 4 / 9 | 5 / 14 |
| Leaves double-precision range | neutron-activation-saturation/exact | proven | 5 / 7 | 6 / 7 | 3 / 3 | 3 / 3 |
| Leaves double-precision range | passive-cable-voltage-step-response/exact | proven | 5 / 6 | 6 / 6 | 4 / 9 | 4 / 4 |
| Leaves double-precision range | tumor-control-probability-poisson/exact | proven | 4 / 4 | 3 / 4 | 3 / 4 | 2 / 3 |
| Leaves double-precision range | graphene-quantum-capacitance/exact | proven | 6 / 7 | 3 / 11 | 6 / 6 | 3 / 6 |

- **All together:** 146 first requests took 6 ms at the median and 20 ms at the most; 145 later requests took 5 ms at
  the median and 20 ms at the most. 21 of the first and 8 of the later ones took more than 10 ms.
- **Nothing was cut off.** 606 requests were sent and every one got the connector's own answer. The tail shows about
  half of the requests (it leaves some out when there are many); all 291 it showed ended `ok`, none `exceededCpu`.
- **It costs less than the version before it.** The same measurement of 0.1.3 on ten of these formulas: first requests
  15 ms at the median and 39 ms at the most (0.1.4: 6 and 20), later ones 7 and 29 (0.1.4: 4 and 15). The Worker
  now runs its calculations once while it starts, and a proof takes the place of the four double-precision runs.
- **The limit is still 10 ms.** Cloudflare allows an isolate to run over it now and then and does not say how often. The
  heaviest requests here do run over it. After a deploy, watch `exceededCpu` in the dashboard for a week; if it shows,
  lower `PROVEN_FUEL` first (100000 still proves 20,990 points instead of 21,515), or set `PROVEN_CALCULATOR = "off"`.
- **The answers were checked there too:** 420 evaluations of the fixture formulas were sent to the test Worker; 350 came
  back proven, each with the same 30 digits the Python package proves.

### Measured processor time per request, on a laptop

These figures are from 0.1.3, before the proving calculator; the requests other than calculations have not changed.

Measured with `worker/scripts/measure-cpu.ts` on a laptop (Apple silicon, Node 25): processor time of the
JavaScript thread around one request, with upstream answers served from memory. "Cold" is a fresh process: code
not yet optimised and every cache empty, as in a new isolate. The local Workers runtime (`wrangler dev`) reports
elapsed time only, not processor time, so these are Node figures for the same code; Cloudflare's processors may be
slower, so read them with a margin.

| Request | Upstream fetches (cold) | Cold: median / highest of 7 runs (ms) | Warm (ms) |
| --- | --- | --- | --- |
| MCP initialize | 0 | 1.0 / 1.1 | 0.08 |
| MCP tools/list | 0 | 1.1 / 1.5 | 0.10 |
| search: two words | 8 | 5.3 / 5.8 | 0.33 |
| search: four words, up to 15 results (the most returned) | 14 | 6.0 / 7.7 | 0.58 |
| search: by symbol | 4 | 3.6 / 3.9 | 0.17 |
| search: field + status | 17 | 5.8 / 7.7 | 0.49 |
| search: status only (reads the title lists) | 41 | 7.7 / 9.5 | 0.65 |
| search: words + status | 19 | 6.2 / 6.8 | 0.64 |
| get_formula, summary | 1 | 3.6 / 3.8 | 0.44 |
| get_formula, full | 1 | 4.3 / 4.7 | 1.00 |
| get_accuracy, with linked audits | 1 | 3.8 / 4.2 | 0.40 |
| get_claims, list (all 142 audits: the index and its five parts) | 6 | 4.7 / 4.9 | 0.96 |
| get_claims, one audit | 1 | 2.9 / 3.6 | 0.21 |
| get_claims, one audit with an absolute error | 1 | 2.9 / 3.2 | 0.15 |
| get_claims, search: one handbook word (30 audits found) | 4 | 4.0 / 4.5 | 0.42 |
| get_claims, search: three words ("abramowitz stegun 26.2.16") | 5 | 4.2 / 4.7 | 0.26 |
| get_claims, search: six words spread over every part (the most fetches) | 9 | 5.1 / 8.4 | 0.32 |
| get_claims, search: nothing found | 3 | 3.5 / 4.5 | 0.16 |
| get_claims, search: one word matches no audit (no results, near matches) | 5 | 4.1 / 4.2 | 0.24 |
| get_claims, a formula with 8 audits | 5 | 4.3 / 5.4 | 0.49 |
| get_claims, a formula with 8 audits, detail=full (164 kB answer) | 13 | 8.3 / 11.4 | 2.12 |
| GET /v1/get_claims?query=abramowitz | 4 | 3.9 / 4.7 | 0.27 |
| search: not in the library (four words, empty result) | 7 | 4.2 / 5.8 | 0.12 |
| search: one word misspelt (empty result, near matches) | 14 | 6.5 / 6.6 | 0.52 |
| search: eight words (the most looked up) | 20 | 6.9 / 7.6 | 0.64 |
| cite_formula | 1 | 3.3 / 3.8 | 0.17 |
| related_formulas | 1 | 2.9 / 3.2 | 0.21 |
| evaluate: closed form (value, three stability runs, five test points) | 1 | 7.4 / 7.6 | 0.70 |
| evaluate: root finding | 1 | 6.4 / 6.7 | 0.55 |
| evaluate: a value below double-precision range that needs more decimal work than the budget (refused with a message) | 1 | 10.4 / 11.1 | 4.00 |
| evaluate: a value beyond double-precision range (answered by the decimal calculator) | 1 | 7.0 / 8.6 | 1.13 |
| evaluate: digits lost to cancellation (answered by the decimal calculator, 15 digits) | 1 | 7.5 / 8.6 | 1.17 |
| evaluate: a formula that approximates another (note beside the value) | 1 | 5.9 / 8.1 | 0.41 |
| evaluate: an integral over the step budget (refused with a message) | 1 | 6.4 / 7.0 | 1.28 |
| evaluate: a heavier integral (refused with a message) | 1 | 6.5 / 7.9 | 1.19 |
| GET /v1/search_formulas | 7 | 4.2 / 5.8 | 0.13 |
| GET /.well-known/mcp.json | 0 | 0.8 / 1.1 | 0.09 |

The decimal calculator on its heaviest work: the 45 evaluations that cost it most (for each of the 9 forms that leave
double-precision range, the 24 that lost too many digits or failed their self-check, and the 12 heaviest that showed
12 digits or fewer, the test point that needs the most work). 36 of the 45 are answered within the budget:

| The 45 heaviest decimal evaluations | Cold: median / highest (ms) | Warm: median / highest (ms) |
| --- | --- | --- |
| answered (36) | 7.9 / 12.6 | 1.8 / 4.7 |
| over the budget, refusal kept (9) | 7.2 / 10.6 | 2.0 / 4.4 |
| the same 36 answered, without the warm-up at start | 15.6 / 25.9 | 2.1 / 4.7 |

What this says, plainly:

- **Warm requests use 0.1 to 2.1 ms: far inside the 10 ms limit**, with room for a processor several times slower.
  The decimal calculator is the one heavier case: 1.1 to 1.2 ms for the two examples in the table, about 1.8 ms at
  the median of its 45 heaviest evaluations and 4.7 ms at the most.
- **A calculation costs 0.5 to 0.7 ms warm** (the value, three more runs to find how many digits are meaningful, and
  five test points). A value outside double-precision range is now answered by the decimal calculator in about a
  millisecond more; one that needs more decimal work than the budget keeps its refusal after about 4 ms.
- **Finding an audit by the words of its name costs 3 to 9 small fetches** (the word index, the parts of it that can
  hold the words, the claims index and the parts that can hold the audits found) and 0.2 to 0.4 ms warm. Listing all
  142 audits reads the index and its five parts: 6 fetches. No request reads `published-claims.json` (870 kB).
- **No request makes more than 41 outgoing requests** (a search by status alone, which reads the title lists); a
  search by words makes at most 20, with eight words. The limit is 50.
- **The first request a new isolate serves costs 1 to 10.4 ms here** (11.4 ms at the highest; 12.6 ms for the
  heaviest decimal evaluation), because its code runs unoptimised and its caches are empty. The warm-up at start
  matters here: without it the first decimal answer of a fresh isolate cost 15.6 ms at the median and up to 26 ms;
  with it, 7.9 ms and up to 12.6 ms, which is what an ordinary calculation's first request costs. The warm-up
  itself takes about 28 ms on this laptop, once per isolate, in the start-up phase (limit: one second). These
  figures were taken on 15 December 2026 while the laptop was doing other work (load average 10 to 21), so read
  the cold column as up to about twice what a quiet machine gives. On a slower processor the heavier first
  requests (a search by status, a calculation, eight audits in full) can pass 10 ms. Cloudflare allows an isolate
  to run over now and then; if it does cut one off, the caller gets Cloudflare's error 1102 and a retry reaches a
  warm isolate. This cannot be removed entirely on the free plan: it is the cost of code running for the first
  time. After a deploy, watch `exceededCpu` in the dashboard for a week; if the decimal calculator shows there,
  lower `WIDE_BUDGET` or set `WIDE_CALCULATOR = "off"`.
- **More digits were measured and do not fit the free plan.** The same 45 evaluations at 20 digits shown cost about a
  third more processor time, and at 30 digits with three test points more than twice as much (warm up to 10.7 ms).
  The hosted connector therefore shows 15 digits; the npm package gives up to 50 and the Python package up to 100
  (proven, with python-flint). On the paid plan: `WIDE_DIGITS = "30"`, `WIDE_BUDGET = "20000"`.
- **What is given up on the free plan:** proofs of integrals, and proofs that need more than the allowance. Of the
  library's 27,580 test points 21,515 are proven here to 30 digits, 483 more are answered with a computed value, and the
  rest are refused with a message that points to the Python package (4,760 points need more than 5,000 steps, 777 a
  function double precision lacks here). In 0.1.3, without proofs, 20,489 points were answered. A search returns at
  most 15 results per request (8 with a status filter and no
  field, or with more than six words), and says how many match in all and where the next page starts; it looks up
  the first eight words of a query and names any it did not look up. A status filter combined with words is applied
  to the 12 best matches and says so.

To repeat the measurement:

```text
cd worker
node scripts/measure-cpu.ts record /tmp/upstream.json      # once, needs the network
node scripts/measure-cpu.ts run /tmp/upstream.json
WARM=off node scripts/measure-cpu.ts run /tmp/upstream.json                    # without the warm-up at start
(cd ../js && node scripts/check-corpus.ts <unzipped snapshot> 2000 --all-points --hosted --points /tmp/points.json)
EXTRA_SCENARIOS=/tmp/points.json node scripts/measure-cpu.ts record /tmp/up2.json   # the evaluations the decimal calculator answers
EXTRA_SCENARIOS=/tmp/points.json node scripts/measure-cpu.ts run /tmp/up2.json
```

On Cloudflare's hardware, through a separate Worker that exists only for the measurement:

```text
cd worker
npx wrangler deploy --config wrangler.measure.toml          # stoodfast-connector-test at mcp-test.stoodfast.com
node scripts/measure-live.ts /tmp/live.json 8 3             # 8 warm rounds, 3 cold runs of each case
npx wrangler delete --config wrangler.measure.toml          # always: the Worker and its address must not stay
```

After deploying, the real figures are in the Cloudflare dashboard (Workers, the Worker, Metrics, CPU time), and
`npx wrangler tail` shows `exceededCpu` outcomes if any occur. If they do occur regularly, lower the search page
size (`SHARD_PAGE_MAX` in `js/src/actions.ts`) before anything else.

## Exact steps

The Cloudflare account exists and wrangler is signed in. Deploying is the coordinator's step, after the owner
confirms the channel.

```text
python scripts/check_wasm.py --fetch   # the proving engine, from this repository's release page; or build it: wasm/build.sh
cd worker
npm install
npx wrangler whoami                 # confirms the account that will own the Worker
npx wrangler deploy                 # checks the engine's SHA-256, then serves https://mcp.stoodfast.com (custom domain in wrangler.toml)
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

Settings are in `worker/wrangler.toml`: where the data is read from, how long files are cached, the work each calculator
may spend, and the switches that turn the proving and the decimal calculator off.
There are no secrets. Request logging is off, to match the privacy statement.

Optional, in the Cloudflare dashboard (free): a rate limiting rule on `/mcp` and `/v1/*`, and a notification when
the daily request allowance is nearly used.

## If the free plan stops being enough

| Sign | Next step | Cost |
| --- | --- | --- |
| Regular `exceededCpu`, or the daily allowance is reached | First lower `PROVEN_FUEL` (or switch proofs off). Workers Paid: 5 minutes of CPU per request allowed, raise `EVAL_MAX_STEPS` and `PROVEN_FUEL` | a monthly base fee plus usage (check current pricing) |
| A shorter, permanent name is wanted | Custom domain `mcp.stoodfast.com`: needs the domain's DNS on Cloudflare; uncomment `[[routes]]` in `wrangler.toml` | none beyond the DNS move |
| Leaving Cloudflare | `worker/src/handler.ts` exports `createHandler(options)`, a plain `(Request) => Promise<Response>`: Deno Deploy (`Deno.serve(createHandler({}))`), Vercel or Netlify edge functions, or any Node 20+ server | each has a free tier (check current pricing) |
| No hosting at all | `uvx stoodfast-mcp` and `npx -y @stoodfast/mcp` run on the user's own machine | none |
