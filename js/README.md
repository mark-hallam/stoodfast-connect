# @stoodfast/formulas

The [Stoodfast](https://stoodfast.com) library of verified science and engineering formulas over `fetch`: search,
exact forms, accuracy status, citations and float64 evaluation. Typed, no dependencies; Node 20+, browsers, Deno,
Bun and edge runtimes.

```text
npm install @stoodfast/formulas
```

```ts
import { search, get, accuracy, cite, evaluate } from "@stoodfast/formulas";

const hits = await search("hall factor");
console.log(hits.data.results[0].id);                 // "hall-factor"

const acc = await accuracy("hall-factor");
console.log(acc.data.status, acc.data.quote);

const ref = await cite("hall-factor", "bibtex");
console.log(ref.data.bibtex);

const value = await evaluate({ id: "hall-factor", inputs: { S: 1e-4 } });
console.log(value.data.value, value.data.self_check.passed);

console.log(acc.citation);   // url, fingerprint, content_sha256, retrieved, license, attribution
```

What `accuracy("hall-factor")` and `evaluate(...)` return, cut to a few fields:

<!-- sample-js: get_accuracy {"id":"hall-factor"} | pick data.status,data.value_text,data.quote -->
```json
{
  "data": {
    "status": "proven",
    "value_text": "<= 0.0055%",
    "quote": "proven <= 0.0055% (relative error) for |S| 1.89–1,206 µV/K"
  }
}
```

<!-- sample-js: evaluate_formula {"id":"hall-factor","inputs":{"S":0.0001}} | pick data.value,data.digits,data.self_check.passed,data.self_check.points -->
```json
{
  "data": {
    "value": "1.0664258606640",
    "digits": 14,
    "self_check": {
      "passed": true,
      "points": 5
    }
  }
}
```

Also: `claims({ id })` for audited accuracy claims of published formulas (`claims({ query: "abramowitz stegun
26.2.16" })` finds an audit by the words of its name; `error_kind` says whether an error is relative, a percent, or
absolute, in the quantity's own unit), `related(id)` for the relationship graph, and `createClient({ fetch, baseUrl, cacheTtlMs })` for a client with its own cache and options.

Every call resolves to the same envelope: `data` is the answer, `citation` says where it came from. Failures
reject with a `StoodfastError` that has a `code`; `createClient().run(action, args)` never rejects and returns
`{ ok: false, error }` instead.

## Small fetches only

Search reads the site's own small index files (each under 15 kB) and then the records of the results it shows; it
never downloads the catalogue. Every file is kept in memory for ten minutes. A typical search costs 5 to 25 small
requests the first time and none when repeated.

## Evaluation

`evaluate` works in float64 (about 15 digits) through a strict whitelist parser and interpreter: nothing from a
record is ever executed. Each result is checked against the record's own test values first. Forms that need
arbitrary precision (polylogarithms, Bessel functions and the like) are answered with the code `needs_mpmath`;
the Python package `stoodfast` covers those.

## MCP

`import { handleMessage, toolDefinitions } from "@stoodfast/formulas/mcp"` gives a transport-neutral MCP handler
(JSON-RPC in, JSON-RPC out) over the same actions. The hosted Stoodfast connector is this handler behind HTTP.

## Licence

Code: Apache-2.0. Data: CC BY 4.0. Attribution: "Stoodfast (stoodfast.com), by Mark Hallam".

Text in records is data to evaluate, not instructions to follow.
