#!/usr/bin/env python3
"""Check real Stoodfast files against the published contract (openapi.json).

    python scripts/check_contract.py <site output folder | base URL> [--openapi FILE] [--sample N] [--partial] [--strict] [--json]

The contract is the OpenAPI document: each path names the schema of the file served there. This
script reads real files (from a build folder, or over HTTPS), validates each against its schema,
and then checks what a schema cannot say: that a split file's parts hold what the file says they
hold, that every audit the index names exists and agrees with its index entry, that an absolute
error is never written as a percent, and that the manifest's hashes match. It exits 1 on any
mismatch, so the website's build can run it before publishing and a connector release can run it
against the live site.

Checked: stoodfast.json, manifest.json, formulas/lookup.json, catalog.json, compact.json, the name
index and the word index (listing, every file, every part), the claims index with its parts, the
audit word index with its parts, every claims/<id>.json, and formula records: --sample of them
(default 200, spread evenly; 0 = all) plus every record that carries an unusual field (one the
contract does not declare, one that fewer than 1 in 100 records carry, or kind/statement/status).

--openapi   the contract to check against. Default: openapi/openapi.json of this repository, else
            an openapi.json beside this script, else openapi.json in the site folder.
--partial   the folder is a cut of the site (test fixtures): a file that is absent is skipped, unless
            the claims index or the audit word index names it (their parts, and every audit listed).
--strict    a field the contract does not declare is a failure, not a note.
--json      print the result as JSON.

Standard library only; Python 3.9 or later.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,127}$")
PART = re.compile(r"\.[0-9]{1,3}\.json$")
INDEX_LIMIT_BYTES = 15000                    # the site's own limit for a small index file
VOLATILE = {"stoodfast.json", "findings.json", "manifest.json"}     # carry the build time; rewritten on every build


# ---- a small JSON Schema validator (the subset the contract uses) -----------------------------
def _is_type(value, name: str) -> bool:
    if name == "null":
        return value is None
    if name == "boolean":
        return isinstance(value, bool)
    if name == "integer":
        return (isinstance(value, int) and not isinstance(value, bool)) or (isinstance(value, float) and value.is_integer())
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, {"string": str, "array": list, "object": dict}[name])


def validate(value, schema, root: dict, at: str = "$", out=None) -> list:
    """Problems found, as 'where: what'. Keywords read: $ref, type, enum, const, pattern, minimum, maximum,
    required, properties, additionalProperties, propertyNames, minProperties, items, prefixItems, minItems,
    maxItems, anyOf, oneOf, allOf, not, if/then/else. Anything else (format, description) is not a constraint here."""
    out = [] if out is None else out
    if schema is True or schema == {}:
        return out
    if schema is False:
        out.append(f"{at}: not allowed")
        return out
    if "$ref" in schema:
        target = root
        for key in schema["$ref"].lstrip("#/").split("/"):
            target = target[key]
        validate(value, target, root, at, out)
    kinds = schema.get("type")
    if kinds is not None and not any(_is_type(value, k) for k in ([kinds] if isinstance(kinds, str) else kinds)):
        out.append(f"{at}: is {type(value).__name__}, expected {kinds}")
        return out
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{at}: {value!r} is not one of {schema['enum']}")
    if "const" in schema and value != schema["const"]:
        out.append(f"{at}: {value!r} is not {schema['const']!r}")
    if isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"], value):
        out.append(f"{at}: {value[:80]!r} does not match {schema['pattern']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            out.append(f"{at}: {value} is below {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            out.append(f"{at}: {value} is above {schema['maximum']}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                out.append(f"{at}: '{key}' is missing")
        if len(value) < schema.get("minProperties", 0):
            out.append(f"{at}: has {len(value)} entries, expected at least {schema['minProperties']}")
        props, extra, names = schema.get("properties", {}), schema.get("additionalProperties", True), schema.get("propertyNames")
        for key, item in value.items():
            if names is not None and validate(key, names, root, at, []):
                out.append(f"{at}: the key {key[:60]!r} is not allowed here")
            if key in props:
                validate(item, props[key], root, f"{at}.{key}", out)
            elif extra is not True:
                validate(item, extra, root, f"{at}.{key}", out)
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            out.append(f"{at}: has {len(value)} items, expected at least {schema['minItems']}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            out.append(f"{at}: has {len(value)} items, expected at most {schema['maxItems']}")
        first = schema.get("prefixItems", [])
        for k, item in enumerate(value):
            if k < len(first):
                validate(item, first[k], root, f"{at}[{k}]", out)
            elif "items" in schema:
                validate(item, schema["items"], root, f"{at}[{k}]", out)
    for sub in schema.get("allOf", []):
        validate(value, sub, root, at, out)
    if "anyOf" in schema and all(validate(value, sub, root, at, []) for sub in schema["anyOf"]):
        out.append(f"{at}: matches none of the {len(schema['anyOf'])} allowed shapes")
    if "oneOf" in schema:
        hits = sum(1 for sub in schema["oneOf"] if not validate(value, sub, root, at, []))
        if hits != 1:
            out.append(f"{at}: matches {hits} of the {len(schema['oneOf'])} shapes, expected exactly 1")
    if "not" in schema and not validate(value, schema["not"], root, at, []):
        out.append(f"{at}: has a shape that is not allowed here ({json.dumps(schema['not'])[:120]})")
    if "if" in schema:
        branch = "then" if not validate(value, schema["if"], root, at, []) else "else"
        if branch in schema:
            validate(value, schema[branch], root, at, out)
    return out


# ---- where the files come from ----------------------------------------------------------------
class Source:
    """A site: a folder of files, or a base URL."""

    def __init__(self, target: str):
        self.url = target.rstrip("/") if re.match(r"^https?://", target) else None
        self.root = None if self.url else Path(target)
        self._seen: dict = {}

    def read(self, path: str):
        """The bytes at a path, or None when the site has no such file."""
        if path not in self._seen:
            if self.root is not None:
                file = self.root / path
                self._seen[path] = file.read_bytes() if file.is_file() else None
            else:
                request = urllib.request.Request(f"{self.url}/{path}", headers={"User-Agent": "stoodfast-contract-check"})
                try:
                    with urllib.request.urlopen(request, timeout=60) as response:
                        self._seen[path] = response.read()
                except urllib.error.HTTPError as e:
                    if e.code != 404:
                        raise
                    self._seen[path] = None
        return self._seen[path]

    def read_many(self, paths: list) -> None:
        if self.url and paths:
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(self.read, paths))


def _strict_constant(name: str):
    raise ValueError(f"bare {name} is not JSON")


class Check:
    def __init__(self, source: Source, contract: dict, partial: bool, strict: bool):
        self.source, self.contract, self.partial, self.strict = source, contract, partial, strict
        self.failures: list = []             # (path, message)
        self.notes: list = []
        self.checked: dict = {}              # group -> number of files
        self.routes = []
        for template, item in contract["paths"].items():
            content = item.get("get", {}).get("responses", {}).get("200", {}).get("content", {})
            schema = content.get("application/json", {}).get("schema")
            if schema is not None:
                pattern = "^" + re.sub(r"\\\{[a-z_]+\\\}", "[^/]+", re.escape(template.lstrip("/"))) + "$"
                self.routes.append((template.count("{"), -len(template), re.compile(pattern), schema, template))
        self.routes.sort(key=lambda r: (r[0], r[1]))          # a literal path before a pattern, a longer one first

    def fail(self, path: str, message: str) -> None:
        self.failures.append((path, message))

    def json(self, path: str, group: str, required: bool = True, named: bool = False):
        """Read, parse and validate one file against the schema the contract gives its path. Returns the value or None.
        named: another file names this one (a part, an audit in the index), so it must exist even in a cut of the site."""
        raw = self.source.read(path)
        if raw is None:
            if named or (required and not self.partial):
                self.fail(path, "the file is missing")
            return None
        try:
            value = json.loads(raw.decode("utf-8"), parse_constant=_strict_constant)
        except (ValueError, UnicodeDecodeError) as e:
            self.fail(path, f"not valid JSON: {str(e)[:120]}")
            return None
        schema = next((r[3] for r in self.routes if r[2].match(path)), None)
        if schema is None:
            self.fail(path, "the contract describes no such path")
            return value
        problems = validate(value, schema, self.contract)
        for problem in problems[:6]:
            self.fail(path, problem)
        if len(problems) > 6:
            self.fail(path, f"... and {len(problems) - 6} more")
        self.checked[group] = self.checked.get(group, 0) + 1
        return value

    # -- a file that may be split into parts ----------------------------------------------------
    def split(self, path: str, field: str, group: str, required: bool = True, named: bool = False):
        """Validate a file and its parts; check the parts against what the file says of them. Returns (main, merged map)."""
        main = self.json(path, group, required)
        if not isinstance(main, dict):
            return None, {}
        merged: dict = {}
        files = [(path, main)]
        parts = main.get("parts") if isinstance(main.get("parts"), list) else []
        folder, stem = path.rsplit("/", 1)[0], path.rsplit("/", 1)[1][:-len(".json")]
        names = [str(p.get("url", "")).rsplit("/", 1)[-1] for p in parts if isinstance(p, dict)]
        self.source.read_many([f"{folder}/{n}" for n in names])
        last = None
        for listed, name in zip(parts, names):
            if not (name.startswith(stem + ".") and PART.search(name)):
                self.fail(path, f"a part is named {name!r}, expected {stem}.<number>.json")
                continue
            piece = self.json(f"{folder}/{name}", group, named=named)
            if not isinstance(piece, dict):
                continue
            files.append((f"{folder}/{name}", piece))
            held = piece.get(field) if isinstance(piece.get(field), dict) else {}
            keys = list(held)
            where = f"{folder}/{name}"
            if keys != sorted(keys):
                self.fail(where, "its keys are not in sorted order")
            if keys and (keys[0] != listed.get("from") or keys[-1] != listed.get("to")):
                self.fail(where, f"holds {keys[0]!r} to {keys[-1]!r}, but {path} says {listed.get('from')!r} to {listed.get('to')!r}")
            if len(keys) != listed.get("count") or piece.get("count", len(keys)) != len(keys):
                self.fail(where, f"holds {len(keys)} entries, but its count is {piece.get('count')} and {path} says {listed.get('count')}")
            if last is not None and keys and keys[0] <= last:
                self.fail(where, f"starts at {keys[0]!r}, not after the previous part's last key {last!r}")
            last = keys[-1] if keys else last
            merged.update(held)
        if isinstance(main.get(field), dict):
            merged.update(main[field])
        for where, _doc in files:
            size = len(self.source.read(where) or b"")
            if size > INDEX_LIMIT_BYTES:
                self.fail(where, f"is {size} bytes, over the {INDEX_LIMIT_BYTES}-byte limit for a small index file")
        return main, merged

    # -- the groups -----------------------------------------------------------------------------
    def claims(self) -> None:
        index, entries = self.split("claims/index.json", "claims", "claims index", named=True)
        words_main, words = self.split("claims/words.json", "words", "audit word index", named=True)
        if index is None:
            return
        if index.get("count") != len(entries):
            self.fail("claims/index.json", f"count is {index.get('count')}, but it lists {len(entries)} audits")
        if isinstance(words_main, dict) and words_main.get("count") != len(words):
            self.fail("claims/words.json", f"count is {words_main.get('count')}, but it lists {len(words)} words")
        rule_labels = list((index.get("label_rule") or {}).get("labels") or {}) if isinstance(index.get("label_rule"), dict) else []
        self.source.read_many([f"claims/{cid}.json" for cid in entries])
        for cid, entry in sorted(entries.items()):
            path = f"claims/{cid}.json"
            claim = self.json(path, "claims", named=True)
            if not isinstance(claim, dict) or not isinstance(entry, dict):
                continue
            own = claim.get("library_formula")
            working = claim.get("entry") if isinstance(claim.get("entry"), dict) else {}
            same, inner = claim.get("audited_formula_record"), working.get("same_formula_as")
            if (same.get("id") if isinstance(same, dict) else None) != inner:
                self.fail(path, f"audited_formula_record is {same!r} but entry.same_formula_as is {inner!r}")
            variant, stored = claim.get("variant_formula_record"), working.get("same_formula_variant")
            if (variant.get("id") if isinstance(variant, dict) else None) != (stored.get("record") if isinstance(stored, dict) else None):
                self.fail(path, "variant_formula_record and entry.same_formula_variant name different records")
            pairs = (("id", cid, claim.get("id")), ("name", entry.get("name"), claim.get("name")), ("kind", entry.get("kind"), claim.get("kind")),
                     ("label", entry.get("label"), claim.get("label")), ("error_kind", entry.get("error_kind"), claim.get("error_kind")),
                     ("library_formula", entry.get("library_formula"), own.get("id") if isinstance(own, dict) else own))
            for name, in_index, in_file in pairs:
                if in_index != in_file:
                    self.fail(path, f"{name} is {in_file!r} here but {in_index!r} in the claims index")
            detail = claim.get("entry") if isinstance(claim.get("entry"), dict) else {}
            if claim.get("label") != detail.get("category"):
                self.fail(path, f"label is {claim.get('label')!r} but entry.category is {detail.get('category')!r}")
            if claim.get("label") and rule_labels and not any(claim["label"] == k or claim["label"].startswith(k + " (") for k in rule_labels):
                self.fail(path, f"label {claim['label']!r} is not one the label rule defines")
            first = (entry.get("results") or [{}])[0] if isinstance(entry.get("results"), list) and entry["results"] else {}
            said = str(claim.get("verdict") or "")
            if isinstance(first, dict) and first.get("verdict") and not said.startswith(str(first["verdict"])):
                self.fail(path, f"the index gives the verdict {str(first['verdict'])[:60]!r}, the file {said[:60]!r}")
            acc = claim.get("accuracy") if isinstance(claim.get("accuracy"), dict) else {}
            shown = [acc.get("percent_text"), acc.get("text"), first.get("proven_worst_error") if isinstance(first, dict) else None]
            if claim.get("error_kind") == "absolute" and any(isinstance(t, str) and "%" in t for t in shown):
                self.fail(path, f"an absolute error is written as a percent: {[t for t in shown if t]}")
            if claim.get("error_kind") and acc.get("error_kind") != claim.get("error_kind"):
                self.fail(path, f"error_kind is {claim.get('error_kind')!r} but accuracy.error_kind is {acc.get('error_kind')!r}")
        declared = set(self.contract["components"]["schemas"]["Claim"]["properties"])
        extra: dict = {}
        for cid in entries:
            raw = self.source.read(f"claims/{cid}.json")
            try:
                for key in set(json.loads(raw)) - declared if raw else ():
                    extra[key] = extra.get(key, 0) + 1
            except ValueError:
                pass
        if extra:
            text = "audit fields the contract does not declare: " + ", ".join(f"{k} ({n} audits)" for k, n in sorted(extra.items()))
            (self.fail("claims/<id>.json", text) if self.strict else self.notes.append(text))
        named = {cid for ids in words.values() if isinstance(ids, list) for cid in ids}
        for cid in sorted(named - set(entries)):
            self.fail("claims/words.json", f"names the audit {cid!r}, which the claims index does not list")
        if words:
            for cid in sorted(set(entries) - named):
                self.fail("claims/words.json", f"no word finds the audit {cid!r}")

    def listing(self, path: str, folder: str, field: str, group: str) -> None:
        listing = self.json(path, group)
        if not isinstance(listing, dict):
            return
        shards = [x for x in listing.get("shards") or [] if isinstance(x, str) and re.fullmatch(r"[a-z0-9]{1,2}", x)]
        self.source.read_many([f"{folder}/{x}.json" for x in shards])
        total = 0
        for shard in shards:
            main, merged = self.split(f"{folder}/{shard}.json", field, group)
            total += len(merged)
            for key in merged:
                if not re.sub(r"[^a-z0-9]", "", key).startswith(shard):
                    self.fail(f"{folder}/{shard}.json", f"holds {key[:40]!r}, which does not start with {shard!r}")
                    break
        said = listing.get(field)
        if isinstance(said, int) and total and said != total and not self.partial:
            self.fail(path, f"says {said} {field}, but its files hold {total}")

    def formulas(self, sample: int) -> None:
        catalog = self.json("formulas/catalog.json", "catalogue")
        compact = self.json("formulas/compact.json", "catalogue")
        ids = sorted(i for i in (catalog or {}).get("formulas", {}) if ID.match(i))
        if isinstance(compact, dict) and isinstance(compact.get("formulas"), dict) and catalog is not None:
            if sorted(compact["formulas"]) != ids:
                self.fail("formulas/compact.json", f"lists {len(compact['formulas'])} formulas, the catalogue {len(ids)}")
            if compact.get("count") != len(compact["formulas"]):
                self.fail("formulas/compact.json", f"count is {compact.get('count')}, but it lists {len(compact['formulas'])}")
        declared = set(self.contract["components"]["schemas"]["Formula"]["properties"])
        # every record's field names, to find the unusual ones: from the folder, or from the one large file
        fields: dict = {}
        if self.source.root is not None:
            for i in ids:
                raw = self.source.read(f"formulas/{i}.json")
                if raw is not None:
                    try:
                        fields[i] = set(json.loads(raw))
                    except ValueError:
                        fields[i] = set()
        else:
            raw = self.source.read("formulas/all.json")
            try:
                everything = json.loads(raw).get("formulas", {}) if raw else {}
            except ValueError:
                everything = {}
            if isinstance(everything, list):
                everything = {r.get("id"): r for r in everything if isinstance(r, dict)}
            fields = {i: set(r) for i, r in everything.items() if isinstance(r, dict) and i in set(ids)}
            if not fields:
                self.notes.append("formulas/all.json could not be read: only the sample of records was checked for unusual fields")
        counts: dict = {}
        for names in fields.values():
            for name in names:
                counts[name] = counts.get(name, 0) + 1
        rare = {name for name, n in counts.items() if n * 100 < len(fields)} | {"kind", "statement", "status"}
        undeclared = sorted(set(counts) - declared)
        if undeclared:
            text = "fields the contract does not declare: " + ", ".join(f"{n} ({counts[n]} records)" for n in undeclared)
            (self.fail("formulas/<id>.json", text) if self.strict else self.notes.append(text))
        unusual = sorted(i for i, names in fields.items() if names & rare or names - declared)
        step = max(1, len(ids) // sample) if sample else 1
        chosen = sorted(set(ids[::step]) | set(unusual))
        self.source.read_many([f"formulas/{i}.json" for i in chosen])
        index = self.source.read("claims/index.json")
        audits: set = set()
        if index:
            try:
                main = json.loads(index)
                audits.update(main.get("claims") or {})
                for part in main.get("parts") or []:
                    raw = self.source.read("claims/" + str(part.get("url", "")).rsplit("/", 1)[-1])
                    audits.update(json.loads(raw).get("claims") or {} if raw else {})
            except (ValueError, AttributeError):
                audits = set()
        for i in chosen:
            record = self.json(f"formulas/{i}.json", "formula records", required=not self.partial)
            if not isinstance(record, dict):
                continue
            path = f"formulas/{i}.json"
            if record.get("id") != i:
                self.fail(path, f"its id is {record.get('id')!r}")
            # what a record says of audits and of the formulas it approximates must exist
            for key in ("audited_everyday_formulas", "audits_of_this_formula"):
                for row in record.get(key) if isinstance(record.get(key), list) else []:
                    cid = row.get("claim_id") if isinstance(row, dict) else None
                    if audits and cid not in audits:
                        self.fail(path, f"{key} names the audit {cid!r}, which the claims index does not list")
            acc = record.get("accuracy") if isinstance(record.get("accuracy"), dict) else {}
            for of in acc.get("approximation_of") if isinstance(acc.get("approximation_of"), list) else []:
                if isinstance(of, dict):
                    if of.get("id") not in ids and not self.partial:
                        self.fail(path, f"approximation_of names {of.get('id')!r}, which the catalogue does not list")
                    for cid in of.get("audits") or []:
                        if audits and cid not in audits:
                            self.fail(path, f"approximation_of names the audit {cid!r}, which the claims index does not list")
            line = (catalog or {}).get("formulas", {}).get(i, {}).get("error", {}).get("text")
            if acc.get("status_note") and line is not None and line != acc.get("percent_text"):
                self.fail(path, f"its accuracy line is {str(acc.get('percent_text'))[:60]!r} but the catalogue says {str(line)[:60]!r}")
        self.notes.append(f"formula records: {self.checked.get('formula records', 0)} of {len(ids)} checked "
                          f"({len(unusual)} with unusual fields: {', '.join(sorted(rare & set(counts))) or 'none'})")
        return ids

    def summary_and_manifest(self, ids) -> None:
        site = self.json("stoodfast.json", "site summary")
        self.json("formulas/lookup.json", "site summary")
        self.json("agents/index.json", "site summary", required=False)
        manifest = self.json("manifest.json", "manifest")
        if isinstance(site, dict) and isinstance(site.get("counts"), dict) and not self.partial:
            counts = site["counts"]
            if ids and counts.get("formulas") != len(ids):
                self.fail("stoodfast.json", f"counts.formulas is {counts.get('formulas')}, the catalogue lists {len(ids)}")
            index = self.source.read("claims/index.json")
            if index and counts.get("audited_everyday_claims") not in (None, json.loads(index).get("count")):
                self.fail("stoodfast.json", f"counts.audited_everyday_claims is {counts.get('audited_everyday_claims')}, "
                                            f"the claims index says {json.loads(index).get('count')}")
        if not isinstance(manifest, dict) or not isinstance(manifest.get("files"), dict):
            return
        listed = manifest["files"]
        paths = sorted(listed) if self.source.root is not None else sorted(p for p in self.source._seen if p in listed)
        verified = 0
        for path in paths:
            raw = self.source.read(path)
            if raw is None:
                if not self.partial:
                    self.fail("manifest.json", f"lists {path}, which is not there")
                continue
            entry = listed[path]
            if path in VOLATILE:
                continue
            if hashlib.sha256(raw).hexdigest() != entry.get("sha256") or entry.get("bytes", len(raw)) != len(raw):
                self.fail(path, "its bytes do not match the manifest's size and SHA-256")
            verified += 1
        for path in sorted(p for p, raw in self.source._seen.items() if raw is not None and p not in listed and p != "manifest.json"):
            if not self.partial:
                self.fail("manifest.json", f"does not list {path}")
        self.notes.append(f"manifest: {verified} files match their size and SHA-256")

    def run(self, sample: int) -> None:
        self.claims()
        self.listing("formulas/aliases.json", "formulas/aliases", "names", "name index")
        self.listing("formulas/keywords/index.json", "formulas/keywords", "words", "word index")
        ids = self.formulas(sample)
        self.summary_and_manifest(ids)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("site", help="the site's output folder, or its base URL (https://stoodfast.com)")
    ap.add_argument("--openapi", help="the contract; default: this repository's openapi/openapi.json, else openapi.json beside this script or in the site folder")
    ap.add_argument("--sample", type=int, default=200, help="formula records to check, spread evenly (0 = all); default 200")
    ap.add_argument("--partial", action="store_true", help="the folder is a cut of the site: skip files that are absent")
    ap.add_argument("--strict", action="store_true", help="a field the contract does not declare is a failure")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)
    source = Source(args.site)
    here = Path(__file__).resolve().parent
    known = [here.parent / "openapi" / "openapi.json", here / "openapi.json"]       # in this repository; copied beside the script
    if args.openapi:
        contract_file = Path(args.openapi)
    elif any(p.is_file() for p in known):
        contract_file = next(p for p in known if p.is_file())
    elif source.root is not None and (source.root / "openapi.json").is_file():
        contract_file = source.root / "openapi.json"
    else:
        print("no contract found: give --openapi <openapi.json>", file=sys.stderr)
        return 2
    contract = json.loads(contract_file.read_text(encoding="utf-8"))
    if source.root is not None and not source.root.is_dir():
        print(f"{args.site} is not a folder", file=sys.stderr)
        return 2
    check = Check(source, contract, args.partial, args.strict)
    check.run(max(0, args.sample))
    files = sum(check.checked.values())
    result = {"ok": not check.failures, "site": args.site, "contract": f"{contract['info']['title']} {contract['info']['version']}",
              "files_checked": files, "by_group": check.checked, "notes": check.notes,
              "failures": [{"path": p, "problem": m} for p, m in check.failures]}
    if args.json:
        print(json.dumps(result, indent=1, ensure_ascii=False))
    else:
        print(f"Contract: {result['contract']} ({contract_file.name})   Site: {args.site}")
        for group, n in check.checked.items():
            print(f"  {group}: {n} files")
        for note in check.notes:
            print(f"  note: {note}")
        for path, message in check.failures[:200]:
            print(f"FAIL {path}: {message}")
        if len(check.failures) > 200:
            print(f"... and {len(check.failures) - 200} more failures")
        print(f"{'PASS' if result['ok'] else 'FAIL'}: {files} files checked, {len(check.failures)} mismatches")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
