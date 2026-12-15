# Changelog

What changed in each release of the Stoodfast connector packages, newest first. Versions: the JavaScript packages
(`@stoodfast/formulas`, `@stoodfast/mcp`), `stoodfast-mcp` and the hosted connector share a number. The Python
package `stoodfast` carries the data snapshot and is released under a dated number, `0.1.<YYYYMMDD>`, whenever the
site's data changes.

## 0.1.1 (15 December 2026)

Follows the site release of 14 December 2026: 1,413 formulas and 142 audited claims.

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
  `stoodfast-mcp` now accepts any `stoodfast` release from 0.1.1 up to, not including, 0.2.
- New: manifests for plugin directories, written from the listing texts by `scripts/build_plugin_files.py`:
  `gemini-extension.json` (Gemini CLI extensions gallery), `plugin.json` and `mcp.json` (Agent Plugins 1.0.0, read by
  Cursor's marketplace and the base of ChatGPT's package) and `listings/antigravity/plugin/` (Antigravity
  Marketplace). PNG icons at 400, 512 (with clear space) and 1024 pixels, drawn from the SVG by
  `scripts/build_icons.py`.

## 0.1.0 (14 December 2026)

First release: the Python library, command line and stdio MCP server (`stoodfast`, `stoodfast-mcp`), the TypeScript
library and `npx` MCP server (`@stoodfast/formulas`, `@stoodfast/mcp`), the hosted connector, the OpenAPI
documents and the dataset export.
