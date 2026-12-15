"""Indexes derived locally from the records: the constants table and the search
documents (symbols, quantities, aliases). They let search by symbol or quantity
work offline, and before the site publishes its own index files. When the site
does publish them, they are merged in (see actions.Library).
"""
from __future__ import annotations

import re
from typing import Callable, Optional

from .accuracy import accuracy_of

_CONST_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,31}$")


def search_doc(record: dict, catalog_entry: Optional[dict] = None) -> dict:
    """The extra, record-derived part of one search document."""
    pure = record.get("pure") or {}
    symbols, meanings = [], []
    for part in ("exact_definition", "most_exact_formula"):
        for name, info in ((pure.get(part) or {}).get("symbols") or {}).items():
            if name not in symbols:
                symbols.append(name)
            meaning = (info or {}).get("meaning")
            if meaning and meaning not in meanings and meaning != "parameter":
                meanings.append(meaning)
    target = record.get("target") or {}
    if target.get("name") and target["name"] not in symbols:
        symbols.insert(0, target["name"])
    aliases = []
    for part in ("formula_in_use", "most_exact_formula"):
        name = (record.get(part) or {}).get("name")
        if isinstance(name, str) and name and name not in aliases:
            aliases.append(name[:200])
    extra = []
    for step in (record.get("lineage") or [])[:12]:
        for k in ("stage", "source"):
            if isinstance(step.get(k), str):
                extra.append(step[k][:200])
    reference = (record.get("checked") or {}).get("reference")
    if isinstance(reference, str):
        extra.append(reference[:300])
    acc = accuracy_of(record, catalog_entry)
    doc = {"s": symbols[:40], "q": (target.get("meaning") or "")[:200], "m": meanings[:40], "a": aliases,
           "x": " | ".join(extra)[:1200], "p": (record.get("plain") or "")[:300],
           "st": acc["status"], "tn": target.get("name") or ""}
    if acc.get("status_note"):
        doc["sn"] = acc["status_note"][:400]             # shown wherever the status is shown
    return doc


def site_names(text: str) -> str:
    """A name as the site's name index writes it: lower case, accents removed, anything
    that is not a letter or digit becomes a space."""
    from .index import fold
    return " ".join(re.findall(r"[a-z0-9]+", fold(text)))


def build_derived(store, ids: list, fetch_pure: Optional[Callable] = None,
                  say: Optional[Callable[[str], None]] = None, alias_paths: Optional[list] = None) -> dict:
    """Build derived/search-index.json and derived/constants.json into the cache."""
    say = say or (lambda _m: None)
    catalog, _ = store.read_json("formulas/catalog.json", live_on_miss=False)
    entries = catalog.get("formulas", {})
    docs, users = {}, {}
    for i in ids:
        record, _doc = store.try_json(f"formulas/{i}.json")
        if not isinstance(record, dict):
            continue
        docs[i] = search_doc(record, entries.get(i))
        pure = record.get("pure") or {}
        for part in ("exact_definition", "most_exact_formula"):
            for name in (pure.get(part) or {}).get("constants") or []:
                if isinstance(name, str) and _CONST_NAME.match(name):
                    users.setdefault(name, []).append(i)
    # The site's own name index (eponyms, common names, formulas in use), folded into one map.
    known = set(ids)
    names: dict = {}
    for path in alias_paths or []:
        listing, _doc = store.try_json(path)
        table = (listing or {}).get("names") if isinstance(listing, dict) else None
        if not isinstance(table, dict):
            continue
        for name, found in table.items():
            if not isinstance(name, str) or not 0 < len(name) <= 200 or not isinstance(found, list):
                continue
            kept = [i for i in found if isinstance(i, str) and i in known]
            if kept:
                slot = names.setdefault(name, [])
                slot.extend(i for i in kept if i not in slot)
    store.write_derived("search-index", {"about": "Search documents derived from the formula records by stoodfast-connect; "
                                                  "'names' is the site's own name index (formulas/aliases/), ids in the site's order.",
                                         "docs": docs, "names": names})

    # Constants: values live in formulas/pure/<id>.json. Keep what is known, fetch what is new.
    known, _ = store.try_json("derived/constants.json")
    table = dict((known or {}).get("constants") or {})
    conflicts = []
    for name in sorted(users):
        if name in table or fetch_pure is None:
            continue
        for i in users[name][:60]:
            doc = fetch_pure(i)
            if doc is None:
                continue
            try:
                pure = doc.json()
            except ValueError:
                continue
            for part in [pure.get("exact_definition")] + list(pure.get("formulas_on_record") or []):
                for cname, value in ((part or {}).get("constant_values") or {}).items():
                    if not (isinstance(cname, str) and _CONST_NAME.match(cname) and isinstance(value, str) and len(value) <= 200):
                        continue
                    if cname in table and table[cname]["value"] != value:
                        conflicts.append(cname)
                    table.setdefault(cname, {"value": value, "from": f"formulas/pure/{i}.json"})
            if name in table:
                break
    store.write_derived("constants", {
        "about": "Physical constants as the pure-form files state them (constant_values). A value is a decimal "
                 "number or an expression in other constants.",
        "constants": table, "conflicts": sorted(set(conflicts))})
    missing = sorted(n for n in users if n not in table)
    say(f"derived: {len(docs)} search documents, {len(names)} names, {len(table)} constants")
    return {"search_documents": len(docs), "names": len(names), "constants": len(table), "constants_missing": missing}
