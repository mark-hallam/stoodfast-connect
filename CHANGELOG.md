# Changelog

What changed in each release of the Stoodfast connector, newest first.

Two numbers are in use, on purpose. The **connector code** has one version (this file's headings): the JavaScript
packages `@stoodfast/formulas` and `@stoodfast/mcp`, the Python package `stoodfast-mcp`, the hosted connector and the
registry manifest all carry it. The Python package `stoodfast` also holds a dated copy of the library, so it is
released whenever the site's data changes under a dated number, `0.1.<YYYYMMDD>`, and says which connector code it
contains (`stoodfast --version`).

## 0.1.5 (December 2026)

### Both shapes of test values are read

- **Test values at exact decimal inputs.** The site is moving to test values whose inputs are exact decimals ("77.4" is
  774/10), each value with the number of digits known and how: proven, with a lower and an upper bound, or computed by two
  methods that agree (`test_values_version` 2). The Python package, the JavaScript package and the hosted connector
  read such inputs as the decimals they are, at every precision. Files without the version keep their meaning (an input
  of up to 17 digits is the float64 number nearest to it) and give the answers they gave.
- **The self-check follows.** A test value is held to the digits it states. Where it carries a proven enclosure, a proven
  result must meet it: a gap between the two is a refusal at any size (`self_check.compared`). Elsewhere the limits are
  the ones there were. The warning that a record's printed values agree to so many digits is for the older shape only.
- **Every value shown follows one rounding rule**: to the digits asked for, a half to the even digit, as in the engine that
  writes the test values (`rounding.py`, `rounding.ts`). Until now a proven value was right to within one unit of its last
  digit but not always the rounded one: a working precision that stopped with the half way point still inside the
  enclosure could show the neighbour (one point of the library at 30 digits), and an exact half way value went down or
  up as its last bits fell. Now the precision is raised until both ends of the enclosure round to the value shown; an
  exact half way value goes to the even digit and the result says so. Computed values follow the same rule.
- **Hosted: a proof is no longer lost when a self-check runs out of its share of the work** while a result is being read;
  the value stood proven and checked already, but was answered as computed.
- **What the printed Python code gives.** `get_formula` passes on `python_digits`, with a sentence where the code gives fewer
  digits than the test values (seven forms), and says that each test input is the exact decimal shown.
- The OpenAPI document describes the new fields, all optional. The dataset has three more columns (`test_values_version`,
  `exact_python_digits`, `most_exact_python_digits`), and its card describes the test values it holds.
- Every conformance question about test values is asked of the same records in both shapes.
- `stoodfast-mcp` 0.1.5 asks for a `stoodfast` release that has this code.

## 0.1.4 (December 2026)

### The hosted calculator proves its digits

- **Proofs at `mcp.stoodfast.com`.** The hosted connector now runs Arb, the ball arithmetic the Python package proves
  with, compiled to WebAssembly. Closed forms, special functions, finite sums and root searches come back with
  `certainty: "proven digits"`, the enclosure, the working precision and the engine's name: the same fields, the same
  words and the same digits as the Python package, 30 by default and up to 100. `proven: true` works there.
  At 30 digits, 21,516 of the library's 27,580 test points are proven within the hosted allowance.
- **What is not proven there, and says so:** integrals (their proof needs more processor time than the free plan gives;
  the Python package proves those over a finite range), infinite sums, and a proof that would need more work than one
  request is allowed. The value is then computed as before, `computed, not proven`, with the reason under
  `not_proven_because`, or refused as before.
- **Forms with Bessel functions, polylogarithms, zeta and the like are answered by the hosted connector for the first
  time**: the engine has the functions that double precision here lacked. So are the nine forms that leave
  double-precision range, at every one of those points tested (2.8e-65686175294 is a value like any other).
- **A work limit that holds.** Processor time cannot be read inside a Worker, so the engine counts its own work and
  stops when the allowance (`PROVEN_FUEL`) is spent; after a stop it is put back to its state when it was ready.
  `PROVEN_CALCULATOR = "off"` switches proofs off without a release, and `/health` says which calculators are on.
- **Processor time, measured on Cloudflare's own hardware** (HOSTING.md): 6 ms at the median for the first request of an
  isolate and 5 ms later, 20 ms at the most; none of the 606 requests was cut off. 0.1.3 took 15 ms and 7 ms on the
  formulas measured with both.
- **Checked three ways:** every enclosure on the fixture site contains mpmath's value at 60 digits; wherever the engine
  and the Python package both prove a point, all 30 digits are the same; and 103 expressions, at least one for each function it
  offers, agree with mpmath.

### The engine, and its licence

- FLINT 3.6.0 (with Arb), GMP 6.3.0 and MPFR 4.2.2 are under the LGPL, version 3 or later. They are compiled unchanged into
  one separate file, `stoodfast-arb.wasm` (5.1 MB), which is in no npm or PyPI package and not in this repository: it
  is published on the release page with its complete source, and `wasm/LICENSING.md` says what the licence asks and how
  it is met. Anyone can rebuild or replace it.
- The build is reproducible: pinned sources and compiler, checked by SHA-256 (`wasm/build.sh`); builds in
  two different folders on the same machine gave the same file, byte for byte. A deploy stops when the file is not the recorded one (`scripts/check_wasm.py`).

### The JavaScript package

- `@stoodfast/formulas` has the proving calculator's code (`Prover`), without the engine. Given the engine it proves
  digits; without it nothing changes: results are `computed, not proven`.

## 0.1.3 (December 2026)

### Proven digits (Python, optional extra `stoodfast[arb]`)

- **A calculator whose digits are proven.** With python-flint installed (`pip install "stoodfast[arb]"`), a pure
  form is evaluated in Arb ball arithmetic: every number carries a guaranteed error bound, and the working precision
  is raised until the final ball pins down the digits asked for (30 by default, up to 100). The result says
  `certainty: "proven digits"` and gives the enclosure (`enclosure.lower`, `enclosure.upper`): the true value of the
  form at the inputs as read lies between them, at any size of number (2.8e-65686175294 is a value like any other).
- **What is proven:** arithmetic, elementary and special functions (gamma family, error functions, Bessel, elliptic,
  zeta, polylogarithm, hypergeometric and others: 92 functions, each checked against mpmath at 60 digits), integrals
  over a finite range through Arb's rigorous integrator (a function with a branch cut answers "not analytic" unless
  its argument is clear of the cut, so a cut is never crossed unseen), integrals inside integrals, finite sums, and
  root searches (the root is located by the secant method and then proven to exist and to be the only root in its
  enclosure, by an interval Newton test).
- **What is not, and says so:** an infinite sum, an integral over an infinite range, an integrand with a singular
  point on the path, a function with no rigorous counterpart. Those are computed with mpmath as before and labelled
  `certainty: "computed, not proven"`, with the reason under `not_proven_because`.
- `stoodfast eval <id> name=value --proven` (and `proven: true` in the action and the MCP tool) returns a value only
  when its digits are proven, and refuses otherwise. Without it, proving is used whenever the extra is installed.
  The environment variable `STOODFAST_BACKEND` (`arb`, `mpmath`, `float64`) names one calculator for a process.
- **Inputs are read exactly, and the result says how.** A decimal string is that exact decimal number. A number
  given as a float is the binary value it holds (0.1 is 0.1000000000000000055...), in full; `inputs_read` gives what
  each input was read as, and a warning names floats that are not short decimals. Before, a float was read as its
  shortest decimal form.
- Every evaluation result now carries `certainty`, `certainty_note` and `inputs_read`, in both languages.
- `scripts/prove_test_values.py` proves every test value of the library and writes a report (see the README).
  On site release 2026-12-15 (27,580 test points): 24,378 are proven; 24,337 have all 30 printed digits proven
  correct when the inputs are read as float64 values, and 816 when they are read as the decimals printed.

### The hosted calculator: any range, more digits (TypeScript)

- **A decimal calculator beside double precision.** Where double precision had to refuse (a value below 2.2e-308 or
  beyond 1.8e308, digits lost to cancellation, an input no float64 can hold), the TypeScript package and the hosted
  connector now evaluate elementary forms in decimal arithmetic of any range (decimal.js 10.6.0, MIT, pinned and
  vendored: no dependency is installed), at two working precisions, and show the digits on which the two agree.
  `backend` is `"decimal"`, and the result says `computed, not proven`.
- erf and erfc of a real argument are computed there too, each with a stated truncation bound (an alternating series
  below 4, a continued fraction whose neighbouring convergents bracket the value above).
- The npm package also gives more than 15 digits of an elementary form when asked (30 by default, 50 at most). The
  hosted connector keeps to its processor-time budget: it uses the decimal calculator only where double precision
  refuses or loses digits, and shows 30 digits at most.
- `proven: true` is refused by the TypeScript package and the hosted connector, with a pointer to the Python package.
- `mp.cbrt` of a negative number is refused (the record's arithmetic gives a complex number there).

### Downloads

- `stoodfast update` and the dataset builder try a file that fails to download three times more, with a short
  pause, and then name every file that failed, with the reason.

## 0.1.2 (December 2026)

### Evaluation: a number is returned only when it means something

- **Outside double-precision range.** A value too small or too large for ordinary double-precision arithmetic (below
  about 2.2e-308, beyond about 1.8e308), or one whose computation leaves that range on the way, is no longer shown
  as `0.00000000000000` or `Infinity`. The answer is a refusal (`needs_mpmath`) that says so and points to the Python
  package with mpmath, which computes such values: for example the Faxen-Lamm sedimentation boundary at
  r = 0.0657 m, which is 2.8131e-65686175294.
- **Meaningful digits.** The double-precision evaluators (the TypeScript package, the hosted connector, and the
  Python package without mpmath) now measure how many digits of a result mean anything: the form is run three more
  times with every step, and every value that is not a whole number, nudged in its last place; the digits on which
  the runs agree are the ones shown, and `digits` in the result says how many. Fewer than six, or a result that
  cannot be told from zero, is a refusal. A value is also never shown to more digits than the evaluator reaches on
  the record's own test values.
- **The self-check counts only what it checked.** A test point whose value on record, or whose computed value, is
  outside double-precision range is "not checked", never a pass. `self_check` reports `complete: false`, how many
  of the record's test values are outside the range (`outside_range`) and how many chosen points were not checked
  (`not_checked`); the result carries a warning. When no test value can be checked, no value is returned.
- **Arbitrary precision confirms itself.** With mpmath, a value is computed again with more working digits and must
  agree to the digits asked for; if it does not, the more precise value takes its place and is confirmed in turn. A
  value that never settles is refused. `value_float` is omitted when double precision cannot hold the value.
- Test values on record with long exponents (such as e-65686175294) are read, in both languages.

### Search and audits

- **An audit search is as strict as the formula search.** `get_claims` with a query returns only audits whose name
  carries every word; a word that matches no audit (as in "abramowitz stegun 7.1.26") gives no results, with the
  word under `unmatched_words` and the audits that carry some of the words under `near_matches`. Generic words
  ("formula", "equation", ...) are left out and named in `words_ignored`.
- **The search limit is the real one.** `limit` is 15 at most (8 for a search by status without a field, or a query
  of more than six words), in the tool schema and everywhere. Every result says how many formulas match (`total`),
  whether more remain (`more`) and where the next page starts (`next_offset`).
- **Names of the site's own files are not ids.** `index`, `catalog`, `all`, `compact`, `graph`, `lookup` and the
  like are answered "no formula or audit has the id" at once, and nothing is fetched.

### What the site says about accuracy

- **"Exact as written".** A formula with no approximation error inside its own stated model is shown as "exact as
  written", never the bare word "exact". The short code `exact` stays for filters (`--status exact`, the tool
  schema, the dataset's `accuracy_status`). The connector reads both wordings of the site's status ("exact" and
  "exact as written").
- **Formulas that approximate another entry.** A record's `accuracy.status_note`, its full accuracy line and
  `approximation_of` (what it approximates, with the audits that say by how much) are shown wherever the status is:
  search results, `get_formula`, `get_accuracy`, citations and beside evaluated values.
- **Audits of a formula itself** (`audits_of_this_formula`) are returned by `get_accuracy` and `get_claims`, apart
  from the audits of other published formulas for the same quantity. An audit names the library entry of the
  audited formula (`audited_formula_record`) apart from the entry it is audited against.
- The BibTeX key of a citation is the key of the site's own `.bib` file (`stoodfast_hall_factor`).

### Hosted connector

- Plain `http://` is answered with a 308 redirect to `https://`; `https://` answers carry
  `Strict-Transport-Security`.

### Versions, contract, documents

- `stoodfast-mcp --version` and the MCP `serverInfo` give the connector version, and beside it the library package
  version and the site release of its copy of the library. `stoodfast-mcp` requires a `stoodfast` release that
  carries this connector code.
- `openapi.json` 1.2.0 declares `status_note`, `approximation_of`, `audits_of_this_formula`,
  `audited_formula_record` and the status wording; `scripts/check_contract.py` also checks that the audits and
  formulas a record names exist.
- The sample outputs in the READMEs are produced by the real commands and checked by
  `scripts/check_readme_samples.py`.
- `scripts/check_corpus.py` and `js/scripts/check-corpus.ts` can evaluate every test point of every form
  (`--all-points`), and the first can compare every test value with the record's own inputs (`--printed-inputs`).

## 0.1.1 (15 December 2026)

Released as the hosted connector and as `stoodfast-mcp` 0.1.1 with `stoodfast` 0.1.20261215 on PyPI. Follows the site
release of 14 December 2026: 1,413 formulas and 142 audited claims.

### Audited claims

- Reads the claims index in the form the site now publishes: when the index is too long for one small file it lists
  parts (`claims/index.1.json`, ...), each holding a slice of the audits in sorted order. The earlier single-file
  form and `published-claims.json` are still read where a cached or bundled copy has them.
- Finds an audit by the words of its name through the site's `claims/words.json`:
  `get_claims` with `query: "abramowitz stegun 26.2.16"` returns the audit of that handbook formula, and
  `query: "abramowitz"` returns all 30 audits that carry the name. When audits carry every word, only those are
  returned; words the index does not hold are named in `words_ignored`.
- Every audit now comes with a `summary` to read first: the site's `label` (`holds`, `holds only to rounding`,
  `too optimistic`, `as printed (correction case)`, ...), the address of the one rule the labels follow
  (`label_rule`), `error_kind`, the proven worst error as the site prints it, the source check and the verdict.
- An absolute error (approximation minus exact value, in the quantity's own unit) is never shown as a percent:
  `error_kind` says which kind it is and `proven_worst_error_text` is the site's own wording, for example
  `<= 1.572e-8 (absolute error)`. A certified constant has a certified value and no label.
- A verdict is passed through exactly as the site gives it.
- `stoodfast update`, the snapshot build, the fixtures build and the dataset build read the audits through the
  index's parts. The dataset's `claims` table gains `label`, `label_rule`, `error_kind`,
  `proven_worst_error_unit`, `proven_upper_bound_text`, `witness_lower_bound_text`, `certified_value`, `claim_text`,
  `source_check`, `source_check_class` and `area`, and the build stops if a row would show an absolute error as a
  percent or if the index lists an audit that has no file.

### Search

- A search returns a formula only when every word of the query matches it, or the whole query is a name, the id or
  a symbol of the formula. This is the site's own rule for its word index ("keep the ids every word lists"). A
  search for something the library does not hold, such as "Black-Scholes option price", now returns an empty result
  with the note "Not in the Stoodfast library: no formula matches every word of the query."
- Formulas that match only some of the words are never results. When there is no result, those that match at least
  half the words are offered under a separate key, `near_matches`, with the words each one lacks; words that match
  nothing at all are listed in `unmatched_words`.
- The Python package carries the site's word index in its snapshot and searches with it, so an offline search gives
  the same results in the same order as the hosted connector (188 of 188 test queries identical).

### Tool descriptions

- Each tool description now says what the tool does, what it takes and what it returns, in one or two plain
  sentences, with no instruction to the assistant about when to call it or how to behave. The facts an assistant
  needs for accuracy (what each status means, which kind of error a figure is) are in the results themselves. Tool
  annotations are unchanged: every tool is read-only and idempotent and has a title.

### Statements of mathematics and statistics

- The site has announced records with a `kind` (identity, inequality, closed form, distribution, statistic) that
  carry a `statement` and a `status` in place of an exact definition. The clients read them: the referee's summary
  is quoted as written, and two statuses are added, `proven-in-part` and `checked` (evidence, not a proof). Only the
  site's own level `proven` is reported as proven.

### Contract

- `openapi/openapi.json` (version 1.1.0) describes the files as they are now: the claims index with its parts, the
  audit word index with its parts, the audit record with its label, error kind, source check and working entry, the
  name and word index listings, and the statement fields of formula records.
- New: `scripts/check_contract.py <site folder or base URL>` validates real files against that document (every
  audit, the indexes and their parts, at least 200 formula records plus every record with an unusual field, the
  catalogue, the lookup recipe, the manifest and the site summary) and checks what a schema cannot say. It uses only
  the Python standard library and exits 1 on any mismatch, so the site's build can run it before publishing.

### Versions and packaging

- `stoodfast --version`, `stoodfast-mcp --version` and the MCP server's `serverInfo` report the package version and
  the site release date of the bundled snapshot.
- New: `scripts/set_version.py <version>` sets the version of the `stoodfast` Python package at release time.
  `stoodfast-mcp` accepts the dated `stoodfast` releases of the 0.1 series.
- New: manifests for plugin directories, written from the listing texts by `scripts/build_plugin_files.py`:
  `gemini-extension.json` (Gemini CLI extensions gallery), `plugin.json` and `mcp.json` (Agent Plugins 1.0.0, read by
  Cursor's marketplace and the base of ChatGPT's package) and `listings/antigravity/plugin/` (Antigravity
  Marketplace). PNG icons at 400, 512 (with clear space) and 1024 pixels, drawn from the SVG by
  `scripts/build_icons.py`.

## 0.1.0 (14 December 2026)

First release: the Python library, command line and stdio MCP server (`stoodfast`, `stoodfast-mcp`), the TypeScript
library and `npx` MCP server (`@stoodfast/formulas`, `@stoodfast/mcp`), the hosted connector, the OpenAPI
documents and the dataset export.
