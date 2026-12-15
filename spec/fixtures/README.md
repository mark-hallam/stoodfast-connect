# Test fixtures

`site/` is a cut of https://stoodfast.com (site release 2026-12-15), served to both test suites as if it
were the site. Built by `scripts/build_fixtures.py`; do not edit by hand.

- **Copied byte for byte** (327 files, each checked against the site's `manifest.json`): formula records,
  every audited claim, the claims index and the audit word index with all their parts, and the
  small index files (names, words, symbols, fields, title lists)
  that the conformance cases read.
- **Cut down to the formulas in the fixture:** `formulas/catalog.json`, `formulas/graph.json`,
  `published-claims.json` (four claims, without the prover runs).
- **Reduced:** `formulas/pure/*.json` hold only the constant values of the real files.

`overlay/` holds older-style flat index files in three different shapes, to test the tolerant reader.

`exact-as-written/` is laid over `site/` for a second set of tests: files of a build of the site whose status
wording is "exact as written" instead of the bare word "exact" (the catalogue, the title and field lists,
a few records and one audit), taken byte for byte from that build (`build_fixtures.py --next-site <folder>`).

The data is licensed CC BY 4.0: Stoodfast (stoodfast.com), by Mark Hallam.
