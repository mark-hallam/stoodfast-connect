# Descriptions

## Name

Stoodfast

## Tagline (under 60 characters)

Verified science formulas, with how accurate each one is.

## Short description (under 100 characters)

Verified science formulas in exact form with proven, measured or reported accuracy. Read-only.

## Medium description (about 300 characters)

Stoodfast is a public library of science and engineering formulas in exact form. This connector lets an assistant
find a formula by name, symbol or what it computes, read its exact definition, compute it, and say how accurate it
is and on what evidence: proven, measured, exact as written, machine-checked or reported. Every answer comes with a citation.

## Long description

Stoodfast (stoodfast.com) is a public library of the formulas of science and engineering in their exact form, each
with the most exact everyday version, test values to check any copy against and a stated accuracy. The connector gives an
assistant seven read-only tools over that library:

- **Search formulas** by name, eponym, symbol, the quantity computed, field or free text.
- **Get one formula**: exact definition, the most exact everyday formula, symbols with units and ranges, and the
  same expression as text, LaTeX, MathML and Python.
- **Evaluate a formula** for given inputs through a strict whitelist evaluator. No code from a record is ever
  executed, and each result is checked against the record's own test values before it is returned.
  Where the form allows it the digits are proven, with a guaranteed interval around the true value; otherwise the
  result says that it was computed and not proven.
- **Get the accuracy** as one unambiguous object: status, error as a fraction and as percent text, the range it
  holds on, the method and a link to the evidence.
- **Get audited claims**: the accuracy quoted for well-known approximations (Swamee-Jain, Haaland, Cooper-Jacob,
  Olivero-Longbothum and others) beside the proven worst error.
- **Cite a formula**: BibTeX, plain text and CSL-JSON with the permanent URL, fingerprint and retrieval date.
- **Related formulas**: what a formula is built on, a limit of, an approximation of, or shares its structure with.

The statuses are kept apart. *Proven* means a worst-case error bound proved over the whole stated range. *Measured*
means the largest error observed on a test grid. *Exact as written* means the formula is evaluated exactly as it is written, with no approximation error inside its own stated model; it says nothing about how well the model matches nature or another entry.
*Machine-checked* means a lab's formal proof that Stoodfast compiled and checked. *Reported* means a lab's report
that has not been independently confirmed. The connector never presents a measured or reported figure as proven.

Every result carries a citation block: source URL, the formula's fingerprint, the SHA-256 of the exact bytes read,
the retrieval date, the data licence and the attribution line.

The connector is read-only. It needs no account and sets no cookies.

## Categories

Science; Engineering; Reference; Research; Education; Developer tools

## Keywords

formulas, equations, physics, engineering, chemistry, mathematics, accuracy, error bounds, citation, LaTeX,
units, verification, Lean, reference data

## Tools

| Tool | What it does |
| --- | --- |
| `search_formulas` | Find formulas by name, alias, symbol, quantity, field or free text |
| `get_formula` | One formula: exact definition, forms, symbols, test values, accuracy |
| `evaluate_formula` | Compute a formula for given inputs, with a self-check |
| `get_accuracy` | Status, value, range, method and evidence for a formula's accuracy |
| `get_claims` | Audits of the accuracy quoted for published everyday formulas |
| `cite_formula` | BibTeX, plain text and CSL-JSON, with licence and attribution |
| `related_formulas` | Neighbours in the relationship graph |

All seven are read-only (`readOnlyHint: true`), idempotent and need no authentication.

## Licence and attribution

Data: Creative Commons Attribution 4.0 International (CC BY 4.0). Attribution: "Stoodfast (stoodfast.com), by Mark Hallam".
Connector code: Apache-2.0.

## Maker

Mark Hallam. Website: https://stoodfast.com
