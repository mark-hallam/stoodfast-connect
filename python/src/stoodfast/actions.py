"""The action layer: the one place where Stoodfast questions are answered.

The command line (cli.py), the MCP server (mcp_server.py) and the library
functions (``stoodfast.search`` and friends) are thin adapters over
``Library.run``. Every action returns the same envelope:

    {"ok": true, "action": ..., "data": {...}, "citation": {...}, "notice": ...}

or ``{"ok": false, "action": ..., "error": {"code", "message", "hint"}}``.
"""
from __future__ import annotations

import math
import re
from typing import Optional

from . import spec
from .accuracy import accuracy_of, brief as accuracy_brief
from .cite import citation as make_citation
from .derive import search_doc
from .errors import (EvaluationTimeout, InvalidInput, NotFound, Refused, StoodfastError)
from .index import SearchIndex, claim_words, empty_search_note, normalize_site_index, site_name, stem, symbol_key, tokens
from .safe_eval import Deadline, build, constant_value, make_backend, parse, read_number, read_test_point
from .safe_eval import _NUMBER as NUMBER_RE
from .store import Doc, Store

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
SUMMARY_FORMS = ("text", "latex", "python")
SITE_STOP = frozenset("and are for from its that the this with".split())   # function words the site's word index leaves out
SITE_MAX_WORDS = 8          # words of one query that are looked up in the site's word index
NEAR_MATCHES = 5


def inputs_text(value, be) -> str:
    return be.to_text(value, 12)


class Result(dict):
    """The envelope, with attribute access to its parts."""

    @property
    def data(self):
        return self.get("data")

    @property
    def citation(self):
        return self.get("citation")

    @property
    def ok(self) -> bool:
        return bool(self.get("ok"))


class Library:
    def __init__(self, store: Optional[Store] = None, **store_options):
        self.store = store or Store(**store_options)
        self._search: Optional[SearchIndex] = None
        self._claim_index: Optional[dict] = None
        self._constants_cache: Optional[dict] = None

    # ------------------------------------------------------------ plumbing
    def _citation(self, doc: Doc, record: Optional[dict] = None, fingerprint: Optional[str] = None) -> dict:
        lic = dict(spec.data_license())
        own = (record or {}).get("license")
        if isinstance(own, str) and own:
            lic.update({"spdx": own, "url": (record or {}).get("license_url") or lic["url"],
                        "attribution": (record or {}).get("attribution") or lic["attribution"]})
        elif isinstance(own, dict):
            lic.update({"spdx": own.get("spdx") or own.get("id") or lic["spdx"], "url": own.get("url") or lic["url"],
                        "attribution": own.get("attribution") or lic["attribution"]})
        out = {"source": "Stoodfast", "url": doc.url or None, "page": (record or {}).get("page"),
               "fingerprint": fingerprint,
               "record_version": ((record or {}).get("identifier") or {}).get("record_version")
               if isinstance((record or {}).get("identifier"), dict) else None,
               "content_sha256": doc.sha256, "retrieved": doc.retrieved,
               "origin": doc.origin, "license": lic["spdx"], "license_url": lic["url"],
               "attribution": lic["attribution"]}
        return {k: v for k, v in out.items() if v is not None or k in ("fingerprint",)}

    @staticmethod
    def _fingerprint(record: dict) -> Optional[str]:
        pure = record.get("pure") or {}
        return ((pure.get("exact_definition") or {}).get("fingerprint")
                or (record.get("most_exact_formula") or {}).get("fingerprint"))

    def _catalog(self):
        cat, doc = self.store.read_json("formulas/catalog.json")
        return cat.get("formulas", {}), cat.get("fields", {}), doc

    def _record(self, formula_id: str):
        spec.check_id(formula_id)
        path = f"formulas/{formula_id}.json"
        try:
            record, doc = self.store.read_json(path)
        except NotFound:
            near = []
            try:
                found = self._index().search(formula_id.replace("-", " "), limit=3)
                near = [i for i in found["ids"] if found["coverage"].get(i, 0) >= 1.0]
            except StoodfastError:
                pass
            raise NotFound(f"no formula with id {formula_id!r} in Stoodfast",
                           hint=("closest ids: " + ", ".join(near)) if near else "use search_formulas to find the id") from None
        if not isinstance(record, dict) or record.get("id") != formula_id:
            raise NotFound(f"the document at {path} is not the record of {formula_id!r}")
        return record, doc

    def _index(self) -> SearchIndex:
        if self._search is None:
            entries, field_names, _ = self._catalog()
            derived, _ = self.store.try_json("derived/search-index.json")
            extra = (derived or {}).get("docs") or {}
            docs = {}
            for i, e in entries.items():
                x = extra.get(i) or {}
                err = e.get("error") or {}
                docs[i] = {
                    "title": e.get("title", ""), "computes": e.get("computes", ""), "fields": e.get("fields") or [],
                    "field_names": {f: field_names.get(f, f) for f in e.get("fields") or []},
                    "plain": x.get("p", ""), "aliases": list(x.get("a") or []), "symbols": list(x.get("s") or []),
                    "quantity": " ".join([x.get("q", "")] + list(x.get("m") or [])), "extra": x.get("x", ""),
                    "target": x.get("tn", ""),
                    "status": x.get("st") or (accuracy_of({"id": i}, e)["status"] if err else "unknown"),
                    "status_basis": "record" if x.get("st") else "catalogue summary",
                    "error_text": err.get("text"),
                }
            known = set(docs)
            site = (self.store._cache_manifest().get("site_indexes") or {})
            for name, default_path in (("aliases", "formulas/aliases.json"), ("symbols", "formulas/symbols.json"),
                                       ("quantities", "formulas/quantities.json")):
                value, _doc = self.store.try_json(site.get(name, default_path), live_on_miss=self.store.mode == "live")
                if value is None:
                    continue
                for key, ids in normalize_site_index(value, known).items():
                    for i in ids:
                        d = docs[i]
                        if name == "aliases" and key not in d["aliases"]:
                            d["aliases"].append(key)
                        elif name == "symbols" and key not in d["symbols"]:
                            d["symbols"].append(key)
                        elif name == "quantities":
                            d["quantity"] += " " + key
            self._search = SearchIndex(docs, (derived or {}).get("names") or {})
        return self._search

    def _constants(self) -> dict:
        if self._constants_cache is None:
            table, _ = self.store.try_json("derived/constants.json")
            merged = dict(spec.constants())                       # shared table, then the newer local harvest
            merged.update((table or {}).get("constants") or {})
            self._constants_cache = merged
        return self._constants_cache

    def _claims(self):
        doc_obj, doc = self.store.read_json("published-claims.json")
        claims = doc_obj.get("formulas") or doc_obj.get("claims") or []
        return [c for c in claims if isinstance(c, dict) and isinstance(c.get("id"), str)], doc_obj, doc

    # ------------------------------------------------------------- actions
    def search_formulas(self, query: str = "", field: Optional[str] = None, symbol: Optional[str] = None,
                        quantity: Optional[str] = None, status: Optional[str] = None,
                        limit: int = 10, offset: int = 0):
        """What counts as a result is the site's own lookup rule (formulas/keywords/index.json): "for several
        words, keep the ids that every word lists". Every word of the query of three letters or more that is not
        a function word must list the formula (the word itself, its singular, or joined to its neighbour: "black
        body" finds "blackbody"), or the whole query must be a name, the id or a symbol of the formula. Otherwise
        the result is empty. Formulas that match only some of the words are never results: when there is no
        result, those that match at least half the words are offered under near_matches."""
        if not (query or field or symbol or quantity or status):
            raise InvalidInput("give a query, or at least one of field, symbol, quantity, status")
        index = self._index()
        entries, field_names, doc = self._catalog()
        query = query or ""
        site_words = self._site_word_search(index, entries, query, symbol) if query.strip() else None
        if site_words is not None:                    # the site's word lists are at hand: its rule, its lists
            allowed = set(index.search("", field, symbol, quantity, status, limit=len(index.docs) + 1)["ids"])
            scores, coverage, matched, words, not_checked = site_words
            order = sorted((i for i in scores if i in allowed), key=lambda i: (-scores[i], i))
            ranked = [i for i in order if coverage.get(i, 0.0) >= 1.0]
            near = []
            if not ranked:
                for i in [i for i in order if coverage.get(i, 0.0) >= 0.5][:NEAR_MATCHES]:
                    have = matched.get(i, set())
                    near.append({"id": i, "coverage": round(coverage.get(i, 0.0), 3),
                                 "matched": [w for w in words if w in have], "missing": [w for w in words if w not in have]})
            ever = set().union(*matched.values()) if matched else set()
            page = ranked[offset: offset + limit]
            found = {"total": len(ranked), "ids": page, "scores": {i: round(scores[i], 4) for i in page},
                     "coverage": {i: 1.0 for i in page}, "near": near,
                     "unmatched": [] if ranked else [w for w in words if w not in ever]}
        else:
            not_checked = []
            found = index.search(query, field, symbol, quantity, status, limit, offset)
        results = []
        for i in found["ids"]:
            e, d = entries[i], index.docs[i]
            hit = {"id": i, "title": e.get("title"), "computes": e.get("computes"), "fields": e.get("fields"),
                   "accuracy": {"status": d["status"], "basis": d["status_basis"],
                                # the catalogue's text says "exact" for a lab's report: never repeat it beside that status
                                "text": d.get("error_text") if d["status"] in ("proven", "measured", "exact") else None},
                   "score": found["scores"].get(i, 0.0), "coverage": found["coverage"].get(i, 0.0),
                   "json": e.get("json") or f"{self.store.base_url}/formulas/{i}.json",
                   "page": f"{self.store.base_url}/formulas/{i}.html"}
            if symbol or (query and len(query.split()) == 1):
                want = symbol_key(symbol or query)
                syms = [s for s in d.get("symbols") or [] if symbol_key(s) == want]
                if syms:
                    hit["matched_symbol"] = syms[0]
            results.append(hit)
        data = {"query": query, "filters": {k: v for k, v in (("field", field), ("symbol", symbol),
                                                               ("quantity", quantity), ("status", status)) if v},
                "total": found["total"], "offset": offset, "count": len(results), "results": results,
                "library_size": len(entries)}
        if site_words is not None:
            data["index"] = "site index files"
        if not results:
            if found["unmatched"]:
                data["unmatched_words"] = found["unmatched"]
            near = [{"id": n["id"], "title": entries[n["id"]].get("title"), "computes": entries[n["id"]].get("computes"),
                     "coverage": n["coverage"], "matched_words": n["matched"], "missing_words": n["missing"],
                     "json": entries[n["id"]].get("json") or f"{self.store.base_url}/formulas/{n['id']}.json"}
                    for n in found["near"] if n["id"] in entries]
            if near and offset == 0:
                data["near_matches"] = near
            data["note"] = empty_search_note(bool(query.strip()), "near_matches" in data)
        if not_checked:
            data["words_not_checked"] = not_checked
            data["words_note"] = f"only the first {SITE_MAX_WORDS} words of a query are checked; the others were not"
        return data, self._citation(doc)

    def _site_words(self, word: str) -> list:
        """Formula ids the site's word index lists for one word (lower case, three letters or more), title matches first."""
        if not re.fullmatch(r"[a-z0-9]{3,64}", word):
            return []
        containers, _main, _doc = self._split_file(f"formulas/keywords/{word[:2]}.json", "words", [word])
        for c in containers:
            if isinstance(c.get(word), list):
                return [i for i in c[word] if isinstance(i, str) and spec.ID_RE.match(i)]
        return []

    def _site_word_search(self, index: SearchIndex, entries: dict, query: str, symbol: Optional[str]):
        """Score a query against the site's word lists, as the hosted connector does. Returns
        (scores, coverage, words matched per formula, the words checked, the words not checked), or None when
        the site's word index is not at hand (an older cache): the caller then ranks with its own index.

        Each word adds ln(1 + 2000/n) * (1 + 0.5 * (1 - position/n)) for a formula at `position` in the word's
        list of n formulas; the sum is scaled by coverage; then +40 when the whole query is a name of the formula
        (+10 more for the first formula under that name), +100 when it is the formula's id, +20 when a one-word
        query is exactly one of its symbols (+40 when that symbol is its output)."""
        live = self.store.mode != "offline"
        listing, _doc = self.store.try_json("formulas/keywords/index.json", live_on_miss=live)
        if not isinstance(listing, dict) or not isinstance(listing.get("shards"), list):
            return None
        phrase = site_name(query)
        all_words = list(dict.fromkeys(w for w in phrase.split(" ") if len(w) >= 3 and w not in SITE_STOP))
        words = all_words[:SITE_MAX_WORDS]
        scores: dict = {}
        matched: dict = {}
        coverage: dict = {}

        def add(ids: list, marks: tuple) -> None:
            weight = math.log(1 + 2000 / max(1, len(ids)))
            for pos, i in enumerate(ids):
                if i not in entries:
                    continue                                  # listed in an index but not in the catalogue: not shown
                scores[i] = scores.get(i, 0.0) + weight * (1 + 0.5 * (1 - pos / len(ids)))
                matched.setdefault(i, set()).update(marks)

        for w in words:
            add(self._site_words(w) or self._site_words(stem(w)), (w,))
        for x, y in zip(words, words[1:]):                    # "black body" also finds "blackbody"
            add(self._site_words(x + y), (x, y))
        for i in list(scores):
            coverage[i] = len(matched[i]) / len(words)
            scores[i] *= (0.3 + 0.7 * coverage[i]) ** 2
        # the whole query as a name; failing that, its words run together ("black body" is listed as "blackbody")
        named = (index.names.get(phrase) or index.names.get(query.strip().lower())
                 or (index.names.get(phrase.replace(" ", "")) if " " in phrase else None) or [])
        for k, i in enumerate(i for i in named if i in entries):
            scores[i] = scores.get(i, 0.0) + 40 + (10 if k == 0 else 0)
            coverage[i] = 1.0
        raw = query.strip()
        if raw.lower() in entries and "-" in raw:
            scores[raw.lower()] = scores.get(raw.lower(), 0.0) + 100
            coverage[raw.lower()] = 1.0
        single = bool(raw) and len(raw.split()) == 1
        if not symbol and single and (len(raw) <= 3 or re.search(r"[_\\{]", raw)):
            want = symbol_key(raw)
            for i, d in index.docs.items():
                if i in entries and any(symbol_key(sym) == want for sym in d.get("symbols") or []):
                    scores[i] = scores.get(i, 0.0) + (40 if d.get("target") == want else 20)
                    coverage[i] = 1.0
        return scores, coverage, matched, words, all_words[SITE_MAX_WORDS:]

    def get_formula(self, id: str, detail: str = "summary", forms: Optional[list] = None):
        record, doc = self._record(id)
        entries, _f, _d = self._catalog_or_empty()
        acc = accuracy_of(record, entries.get(id))
        cit = self._citation(doc, record, self._fingerprint(record))
        if detail == "full":
            return {"record": record, "accuracy": acc}, cit
        wanted = [f for f in (forms or SUMMARY_FORMS) if f in ("text", "latex", "mathml", "python")]
        pure = record.get("pure") or {}

        def pure_part(part):
            p = pure.get(part)
            if not isinstance(p, dict):
                return None
            return {"fingerprint": p.get("fingerprint"), "forms": {f: p.get(f) for f in wanted if p.get(f)},
                    "symbols": p.get("symbols"), "constants": p.get("constants"), "functions": p.get("functions"),
                    "test_values": {"count": len(p.get("test_values") or []), "sample": (p.get("test_values") or [])[:3]}}
        exact = record.get("exact_definition") or {}
        mef = record.get("most_exact_formula")
        lean = record.get("lean") or {}
        data = {
            "id": record.get("id"), "title": record.get("title"), "computes": record.get("computes"),
            "plain": record.get("plain") or None, "fields": record.get("fields"), "target": record.get("target"),
            "exact_definition": {"text": exact.get("text"), "closed_form_exists": exact.get("closed_form_exists"),
                                 "code": exact.get("code"), "pure": pure_part("exact_definition")},
            "most_exact_formula": ({k: mef.get(k) for k in ("id", "name", "expression", "tuned_numbers", "label",
                                                            "largest_error", "largest_error_text", "error_status",
                                                            "record", "judged") if mef.get(k) not in (None, "")}
                                   | {"pure": pure_part("most_exact_formula")}) if isinstance(mef, dict) else None,
            "formula_in_use": record.get("formula_in_use"),
            "times_more_accurate": record.get("times_more_accurate"),
            "accuracy": acc,
            "defined_for": record.get("defined_for") or None, "newness": record.get("newness") or None,
            "published_values": (record.get("published_values") or [])[:3],
            "lean": ({"kind": lean.get("best_kind"), "repository": lean.get("repository"), "commit": lean.get("commit"),
                      "proved": [l.get("proved") for l in (lean.get("links") or [])[:3]]} if lean else None),
            "checked": record.get("checked"),
            "provenance": record.get("provenance"),
            "related_count": len(record.get("links") or []),
            "urls": {"page": record.get("page"), "json": record.get("json"), "pure": pure.get("file")},
            "evaluable": bool(isinstance((pure.get("exact_definition") or {}).get("python"), dict)),
        }
        return {k: v for k, v in data.items() if v is not None}, cit

    def _catalog_or_empty(self):
        try:
            return self._catalog()
        except StoodfastError:
            return {}, {}, None

    def get_accuracy(self, id: str):
        record, doc = self._record(id)
        entries, _f, _d = self._catalog_or_empty()
        acc = accuracy_of(record, entries.get(id))
        linked = self._claims_for_formula(record)             # explicit links from the site only
        if linked:
            acc["audited_claims"] = [{k: c[k] for k in ("id", "name", "kind", "formula", "range", "proven_worst_error",
                                                         "claim_quoted", "verdict", "json") if c.get(k) is not None}
                                     for c in linked]
        return acc, self._citation(doc, record, (acc.get("applies_to") or {}).get("fingerprint") or self._fingerprint(record))

    def cite_formula(self, id: str, style: str = "all"):
        record, doc = self._record(id)
        entries, _f, _d = self._catalog_or_empty()
        acc = accuracy_of(record, entries.get(id))
        cit = self._citation(doc, record, self._fingerprint(record))
        full = make_citation(record, cit, acc["quote"] if acc["status"] != "unknown" else "")
        data = {"id": id, "title": record.get("title")}
        keep = ("bibtex", "plain", "csl") if style == "all" else (style,)
        data.update({k: full[k] for k in keep})
        data.update({k: full[k] for k in ("attribution", "license", "license_url", "primary_sources") if full.get(k)})
        if full.get("site_citation"):
            data["site_citation"] = full["site_citation"]
        data["how_to_cite"] = ("Cite the Stoodfast record for the exact form, the test values and the accuracy figure; "
                               "cite the primary sources for the original result.")
        return data, cit

    def related_formulas(self, id: str, type: Optional[str] = None, limit: int = 25):
        record, doc = self._record(id)
        links = record.get("links")
        source_doc = doc
        if not isinstance(links, list):
            graph, source_doc = self.store.read_json("formulas/graph.json")
            titles = {n.get("id"): n for n in graph.get("nodes", [])}
            links = []
            for l in graph.get("links", []):
                if l.get("from") == id or l.get("to") == id:
                    other = l["to"] if l.get("from") == id else l["from"]
                    node = titles.get(other, {})
                    links.append({"type": l.get("type"), "direction": "out" if l.get("from") == id else "in",
                                  "to": other, "to_title": node.get("title"), "kind": node.get("kind"), "note": l.get("note", "")})
        want = type.strip().lower() if type else None
        types: dict = {}
        out = []
        for l in links:
            if not isinstance(l, dict):
                continue
            t = str(l.get("type") or "")
            types[t] = types.get(t, 0) + 1
            if want and t.lower() != want:
                continue
            other = l.get("to")
            item = {"id": other, "title": l.get("to_title"), "type": t, "direction": l.get("direction"),
                    "kind": l.get("kind"), "note": l.get("note") or None}
            if l.get("kind") == "formula" and isinstance(other, str) and spec.ID_RE.match(other):
                item["json"] = f"{self.store.base_url}/formulas/{other}.json"
            out.append({k: v for k, v in item.items() if v is not None})
        data = {"id": id, "title": record.get("title"), "total": len(out), "types": types,
                "reading": "direction 'out' reads: this formula <type> the other; 'in' reads: the other <type> this formula",
                "related": out[:limit]}
        return data, self._citation(source_doc, record, self._fingerprint(record))

    # ---- audited claims ---------------------------------------------------
    # Links between an audit and a library formula are taken only from what the site states:
    # the formula record's audited_everyday_formulas, and library_formula in the claims index
    # and in claims/<id>.json. Nothing is inferred from names.
    #
    # The claims index comes in two shapes, both read here: one file with a "claims" map, or
    # (when that would pass the site's 15 kB limit) a file that lists "parts", each part holding
    # a slice of the map in sorted id order. An older site has only published-claims.json.
    def _split_file(self, path: str, field: str, keys=None):
        """The containers under ``field`` in a file and in its parts. ``keys``: read only the
        parts whose from-to range can hold one of them (None: every part). Returns (containers, main, Doc)."""
        live = self.store.mode != "offline"
        main, doc = self.store.try_json(path, live_on_miss=live)
        if not isinstance(main, dict):
            return [], None, None
        out = [main[field]] if isinstance(main.get(field), dict) else []
        folder, stem = path.rsplit("/", 1)[0], path.rsplit("/", 1)[1][:-len(".json")]
        for part in main.get("parts") or []:
            if not isinstance(part, dict):
                continue
            name = str(part.get("url", "")).rsplit("/", 1)[-1]
            if not re.fullmatch(re.escape(stem) + r"\.[0-9]{1,3}\.json", name):
                continue
            if keys is not None and not any(str(part.get("from")) <= k <= str(part.get("to")) for k in keys):
                continue
            piece, _d = self.store.try_json(f"{folder}/{name}", live_on_miss=live)
            if isinstance(piece, dict) and isinstance(piece.get(field), dict):
                out.append(piece[field])
        return out, main, doc

    def _claims_index(self, only_ids=None):
        """({claim id: entry}, about, Doc). ``only_ids``: read only the parts that can hold these ids."""
        containers, main, doc = self._split_file("claims/index.json", "claims", only_ids)
        if main is not None and (containers or main.get("parts") or isinstance(main.get("claims"), dict)):
            entries = {}
            for c in containers:
                entries.update({k: v for k, v in c.items() if spec.ID_RE.match(k) and isinstance(v, dict)})
            about = {"about": main.get("about"), "label_rule_note": main.get("label_rule_note"),
                     "label_rule": f"{self.store.base_url}/claims/index.json" if main.get("label_rule") else None,
                     "count": main.get("count")}
            return entries, about, doc
        claims, whole, doc = self._claims()                   # the oldest layout: one large file
        built = {}
        for c in claims:
            name = c.get("title") or c.get("formula")
            absolute = c.get("error_kind") == "absolute"      # then the site's own text, never a percent
            built[c["id"]] = {"name": name, "kind": c.get("kind") or "proven error bound",
                              "label": c.get("category"), "error_kind": c.get("error_kind"),
                              "library_formula": self._library_formula(c),
                              "results": [{"name": name, "range": c.get("range_text") or c.get("proven_range"),
                                           "proven_worst_error": c.get("proven_upper_bound_text") if absolute
                                           else c.get("proven_upper_bound_pct"), "verdict": c.get("verdict")}]}
        return built, {"about": whole.get("_about") or whole.get("about"), "method": whole.get("method")}, doc

    @staticmethod
    def _library_formula(claim: dict) -> Optional[str]:
        """The library formula a claim file or index entry names, or None."""
        v = claim.get("library_formula")
        if isinstance(v, dict):
            v = v.get("id")
        if not isinstance(v, str):
            v = next((claim[k] for k in ("formula_id", "library_id", "parent_formula") if isinstance(claim.get(k), str)), None)
        return v if isinstance(v, str) and spec.ID_RE.match(v) else None

    def _one_claim(self, claim_id: str):
        """(claim, Doc): the claim's own file, or its entry in published-claims.json."""
        own, doc = self.store.try_json(f"claims/{claim_id}.json", live_on_miss=self.store.mode != "offline")
        if isinstance(own, dict) and own.get("id") == claim_id:
            return own, doc
        if self.store.has_local("claims/index.json"):
            return None, None                                  # a site with claim files: the big file is not consulted
        try:
            claims, _whole, doc = self._claims()
        except StoodfastError:
            return None, None
        return next(((c, doc) for c in claims if c["id"] == claim_id), (None, None))

    @staticmethod
    def _claim_summary(c: dict, full: bool = False) -> dict:
        if full:
            return dict(c)
        drop = {"runs", "lemmas", "lemma_details", "lemma_bounds", "box_bound", "entry", "wall_seconds", "full_file"}
        return {k: v for k, v in c.items() if k not in drop}

    @staticmethod
    def _claim_reading(c: dict) -> dict:
        """What to read off one audit, every value exactly as the site gives it. An absolute error
        is never turned into a percent: the site's own text for the figure is passed on."""
        acc = c.get("accuracy") if isinstance(c.get("accuracy"), dict) else {}
        kind = c.get("error_kind") or acc.get("error_kind")
        if kind == "absolute":                                 # the site's own text; the percent fields are not read
            text = acc.get("text") or c.get("proven_upper_bound_text")
        else:                                                  # relative (the one-file layout has no accuracy object)
            text = acc.get("percent_text") or c.get("proven_upper_bound_pct")
        first = (c.get("results") or [{}])[0] if isinstance(c.get("results"), list) else {}
        rule = c.get("label_rule") if isinstance(c.get("label_rule"), str) else None
        out = {"id": c.get("id"), "name": c.get("name") or c.get("title") or c.get("formula"), "kind": c.get("kind"),
               "label": c.get("label") or c.get("category"), "label_rule": rule, "error_kind": kind,
               "proven_worst_error_text": text, "proven_worst_error": acc.get("value", c.get("proven_upper_bound")),
               "unit": acc.get("unit") if acc.get("value") is not None else None,
               "range": acc.get("range") or c.get("range_text") or c.get("proven_range"),
               "certified_value": first.get("certified_value") if isinstance(first, dict) else None,
               "verdict": c.get("verdict"), "source_check": c.get("source_check"),
               "citation": c.get("citation"), "page": c.get("page")}
        return {k: v for k, v in out.items() if v is not None}

    def _claims_for_formula(self, record: dict) -> list:
        """Audits the site links to this formula. Explicit links only.

        A record that lists its audits is taken at its word. A record in the site's current layout
        (it carries an ``accuracy`` object) that lists none has none. Only for an older record is
        the claims index searched for audits that name the formula."""
        fid = record.get("id")
        out, seen = [], set()
        stated = record.get("audited_everyday_formulas")
        for a in stated if isinstance(stated, list) else []:
            cid = (a.get("claim_id") or a.get("id")) if isinstance(a, dict) else None
            if isinstance(cid, str) and spec.ID_RE.match(cid) and cid not in seen:
                seen.add(cid)
                out.append({"id": cid, "match": "linked", **{k: v for k, v in a.items() if k not in ("claim_id", "id")}})
        if isinstance(stated, list) or isinstance(record.get("accuracy"), dict):
            return out
        try:
            index, _about, _doc = self._claims_index()
        except StoodfastError:
            index = {}
        for cid, entry in sorted(index.items()):
            if cid not in seen and entry.get("library_formula") == fid:
                seen.add(cid)
                out.append({"id": cid, "match": "linked", "name": entry.get("name"), "kind": entry.get("kind"),
                            "results": entry.get("results"), "json": f"{self.store.base_url}/claims/{cid}.json"})
        return out

    def _claim_row(self, cid: str, e: dict) -> dict:
        row = {"id": cid, "name": e.get("name"), "kind": e.get("kind"), "label": e.get("label"),
               "error_kind": e.get("error_kind"), "library_formula": e.get("library_formula"),
               "results": e.get("results"), "json": f"{self.store.base_url}/claims/{cid}.json"}
        return {k: v for k, v in row.items() if v is not None}

    def _claim_search(self, query: str):
        """Audit ids for a query, by the words of their names (the site's claims/words.json).
        Returns ({id: [words matched]}, words used, words ignored), or None when the site has no such file."""
        asked = list(dict.fromkeys(claim_words(query)))
        containers, main, _doc = self._split_file("claims/words.json", "words", asked)
        if main is None:
            return None
        table = {}
        for c in containers:
            table.update(c)
        used = [w for w in asked if isinstance(table.get(w), list)]
        hits: dict = {}
        for w in used:
            for cid in table[w]:
                if isinstance(cid, str) and spec.ID_RE.match(cid):
                    hits.setdefault(cid, []).append(w)
        return hits, used, [w for w in asked if w not in used]

    def get_claims(self, id: Optional[str] = None, query: Optional[str] = None, detail: str = "summary"):
        full = detail == "full"
        reading = spec.load()["claims"]
        if id:
            spec.check_id(id)
            claim, doc = None, None
            listed = None                                     # None: no local index to say whether the id is an audit
            if self.store.has_local("claims/index.json"):
                listed = id in self._claims_index([id])[0]
            if listed is not False:
                claim, doc = self._one_claim(id)
            if claim is None and listed:
                raise NotFound(f"the audit {id!r} is listed but its file could not be read",
                               hint="run 'stoodfast update', or use --live")
            if claim is not None:
                linked = self._library_formula(claim)
                data = {"kind": "claim", "summary": self._claim_reading(claim), "claim": self._claim_summary(claim, full),
                        "error_kinds": reading["error_kinds"], "reading": reading["reading"]}
                if linked:
                    data["library_formula"] = {"id": linked, "match": "linked",
                                               "json": f"{self.store.base_url}/formulas/{linked}.json"}
                return data, self._citation(doc, claim)
            record, rdoc = self._record(id)               # NotFound if it is neither an audit nor a formula
            linked = self._claims_for_formula(record)
            index, about, index_doc = self._claims_index([c["id"] for c in linked]) if linked else ({}, {}, None)
            rows = []
            for c in linked:
                entry = index.get(c["id"]) or {}
                row = dict(c)
                for k in ("label", "error_kind"):             # the site's label, from its index, beside the record's own fields
                    if entry.get(k) is not None:
                        row.setdefault(k, entry[k])
                if full:
                    row = {**(self._one_claim(c["id"])[0] or {}), **row}
                rows.append(row)
            data = {"kind": "claims_for_formula", "formula": {"id": id, "title": record.get("title")},
                    "count": len(rows), "claims": rows, "label_rule": about.get("label_rule"),
                    "label_rule_note": about.get("label_rule_note"), "error_kinds": reading["error_kinds"]}
            if not rows:
                data["note"] = "The site links no audited claim to this formula."
            from_record = bool(record.get("audited_everyday_formulas"))
            cite_doc = rdoc if from_record or index_doc is None else index_doc
            return ({k: v for k, v in data.items() if v is not None},
                    self._citation(cite_doc, record if cite_doc is rdoc else None))
        if query:
            found = self._claim_search(query)
            if found is not None:
                hits, used, ignored = found
                index, about, index_doc = self._claims_index(list(hits))
                order = sorted((c for c in hits if c in index), key=lambda c: (-len(hits[c]), c))
                if any(len(hits[c]) == len(used) for c in order):      # the site's rule: keep the ids every word lists
                    order = [c for c in order if len(hits[c]) == len(used)]
                rows = [{**self._claim_row(c, index[c]), "matched_words": hits[c],
                         "coverage": round(len(hits[c]) / len(used), 3)} for c in order]
                data = {"kind": "claim_list", "query": query, "count": len(rows), "claims": rows,
                        "words_used": used, "words_ignored": ignored, "index": "site word index",
                        "label_rule": about.get("label_rule"), "label_rule_note": about.get("label_rule_note"),
                        "about": about.get("about"), "error_kinds": reading["error_kinds"]}
                if not rows:
                    data["note"] = "No audit carries these words in its name. Stoodfast may not have audited this formula: say so."
                elif all(r["coverage"] < 1 for r in rows):
                    data["note"] = "No audit carries every word (coverage < 1): these are partial matches."
                return {k: v for k, v in data.items() if v is not None}, self._citation(index_doc)
        index, about, index_doc = self._claims_index()
        rows = [self._claim_row(cid, e) for cid, e in sorted(index.items())]
        if query:                                             # an older site with no word index: rank the names here
            docs = {r["id"]: {"title": str(r.get("name") or ""),
                              "extra": str(r.get("library_formula") or "").replace("-", " ")} for r in rows}
            order = SearchIndex(docs).search(query, limit=200)["ids"]
            by_id = {r["id"]: r for r in rows}
            rows = [by_id[i] for i in order]
        data = {"kind": "claim_list", "query": query, "count": len(rows), "claims": rows,
                "label_rule": about.get("label_rule"), "label_rule_note": about.get("label_rule_note"),
                "about": about.get("about"), "method": about.get("method"), "error_kinds": reading["error_kinds"]}
        return {k: v for k, v in data.items() if v is not None}, self._citation(index_doc)

    # ---- evaluation -------------------------------------------------------
    eval_time_limit = 20.0          # seconds; adapters may change it (the command line's --time-limit)

    def evaluate_formula(self, id: str, inputs: dict, form: str = "auto", digits: int = 30,
                         time_limit: Optional[float] = None, backend: str = "auto"):
        time_limit = time_limit or self.eval_time_limit
        limits = spec.load()["limits"]
        record, doc = self._record(id)
        if not isinstance(inputs, dict):
            raise InvalidInput("inputs must be an object of symbol name to value")
        if len(inputs) > limits["inputs_max"]:
            raise InvalidInput(f"too many inputs (limit {limits['inputs_max']})")
        for name in inputs:
            if not isinstance(name, str) or not _NAME.match(name):
                raise InvalidInput(f"input name {str(name)[:40]!r} is not a symbol name")
        if not isinstance(digits, int) or isinstance(digits, bool) or not limits["digits_min"] <= digits <= limits["digits_max"]:
            raise InvalidInput(f"digits must be between {limits['digits_min']} and {limits['digits_max']}")
        pure = record.get("pure") or {}
        candidates = {}
        for key, part in (("exact", "exact_definition"), ("most_exact", "most_exact_formula")):
            p = pure.get(part)
            if isinstance(p, dict) and isinstance(p.get("python"), dict) and isinstance(p["python"].get("target"), str):
                candidates[key] = p
        if not candidates:
            raise Refused(f"{id} has no evaluable pure form on record",
                          hint="get_formula shows the definition as text; some records have no closed expression")
        if form != "auto" and form not in candidates:
            raise Refused(f"{id} has no {form.replace('_', ' ')} pure form on record",
                          hint="forms on record: " + ", ".join(candidates))

        # Parse (and whitelist-check) every form on record before anything is computed.
        table = self._constants()
        plans = {}
        for key, p in candidates.items():
            target = parse(p["python"]["target"])
            listed = [c for c in (p.get("constants") or []) if isinstance(c, str)]
            symbols = p.get("symbols") if isinstance(p.get("symbols"), dict) else {}
            input_fns = {k[6:]: parse(src) for k, src in p["python"].items()
                         if k.startswith("input:") and isinstance(src, str) and _NAME.match(k[6:])}
            ordered = list(target.args)
            for fn in input_fns.values():
                ordered += [a for a in fn.args if a not in ordered]
            consts = [a for a in ordered if a in listed or (a not in symbols and a in table)]
            plans[key] = {"part": p, "target": target, "consts": consts, "input_fns": input_fns, "symbols": symbols,
                          "params": [a for a in ordered if a not in consts and a not in input_fns]}

        given = set(inputs)

        def how(key):
            """('direct', None, None), ('solve', unknown parameter, the input it is solved from) or None."""
            plan = plans[key]
            params = set(plan["params"])
            # a symbol the record declares but this expression does not use may be given; it is ignored
            unused = set(plan["symbols"]) - params - set(plan["input_fns"]) - set(plan["consts"])
            free = given - set(plan["consts"]) - unused
            if free == params:
                return ("direct", None, None)
            unknown, extra = params - free, free - params
            if len(unknown) == 1 and extra and extra <= set(plan["input_fns"]):
                u = next(iter(unknown))
                if all(set(plan["input_fns"][n].args) <= (free | set(plan["consts"]) | {u}) for n in extra):
                    return ("solve", u, sorted(extra))
            return None

        order = ["exact", "most_exact"] if form == "auto" else [form]
        ways = {k: how(k) for k in order if k in plans}
        key = next((k for k in order if ways.get(k) and ways[k][0] == "direct"), None) \
            or next((k for k in order if ways.get(k)), None)
        if key is None:
            needs = {k: {"inputs": plans[k]["params"],
                         **({"or_instead_of_one_input": sorted(plans[k]["input_fns"])} if plans[k]["input_fns"] else {}),
                         "symbols": {n: plans[k]["symbols"].get(n) for n in plans[k]["params"] + sorted(plans[k]["input_fns"])
                                     if plans[k]["symbols"].get(n)}}
                     for k in order if k in plans}
            raise InvalidInput(f"the inputs given ({', '.join(sorted(given)) or 'none'}) do not fit {id}",
                               hint="give exactly the inputs one form needs", needs=needs)
        mode, unknown, solve_from = ways[key]
        plan = plans[key]
        part = plan["part"]
        deadline = Deadline(time_limit)

        def attempt(extra_dps: int) -> dict:
            be = make_backend(digits, deadline, backend, extra_dps)
            warnings, const_values, const_shown = [], {}, {}

            # Constants come from the shared table. The caller may override a constant the form
            # itself takes; a constant that another constant is built from always keeps the table's
            # value, so a symbol of the formula that shares a name with a constant (h, c, R, ...)
            # can never leak into, say, the Stefan-Boltzmann constant.
            table_values: dict = {}

            def from_table(name, trail=()):
                if name not in table_values:
                    if name in trail or len(trail) > 8:
                        raise Refused(f"constant {name!r} is defined in terms of itself")
                    entry = table.get(name)
                    if not entry:
                        raise Refused(f"the value of constant {name!r} is not known to this client",
                                      hint="pass it as an input, or run 'stoodfast update'")
                    names = [] if NUMBER_RE.match(entry["value"].strip()) else \
                        re.findall(r"(?<![0-9.A-Za-z_])[A-Za-z_][A-Za-z0-9_]*", entry["value"])
                    deps = {d: from_table(d, trail + (name,)) for d in names if d != "pi" and d in table}
                    table_values[name] = constant_value(entry["value"], deps, be)
                return table_values[name]
            for c in plan["consts"]:
                if c in inputs:
                    const_values[c] = read_number(c, inputs[c], be, limits["input_value_chars"])
                    const_shown[c] = str(inputs[c])
                    warnings.append(f"constant {c} overridden by the caller")
                else:
                    const_values[c] = from_table(c)
                    const_shown[c] = table[c]["value"]
            shown = dict(const_shown)
            user = {n: read_number(n, v, be, limits["input_value_chars"]) for n, v in inputs.items()
                    if n not in plan["consts"]}
            ignored = sorted(n for n in user if n not in plan["params"] and n not in plan["input_fns"])
            if ignored:
                warnings.append(f"{', '.join(ignored)} given but not used: this form does not depend on "
                                + ("it" if len(ignored) == 1 else "them"))
            run_target = build(plan["target"], be)
            input_runs = {n: build(fn, be) for n, fn in plan["input_fns"].items()}
            env = dict(const_values)
            env.update({n: v for n, v in user.items() if n in plan["params"]})
            solved = None
            if mode == "solve":
                solved = self._solve_parameter(unknown, solve_from, plan, input_runs, user, env, be, deadline)
                env[unknown] = solved["value"]
                warnings.extend(solved.pop("warnings"))
            computed = self._fill_inputs(plan, input_runs, env)
            env.update({n: v for n, v in user.items() if n in plan["input_fns"]})     # as given, not as recomputed
            self._range_warnings(plan, env, record, key, be, warnings)
            value = run_target({n: env[n] for n in plan["target"].args})
            check = self._self_check(plan, run_target, input_runs, const_values, be, deadline, digits)
            return {"be": be, "value": value, "computed": computed, "solved": solved, "check": check,
                    "warnings": warnings, "constants": shown, "user": user, "const_values": const_values}

        # Precision ladder: when the record's test values are not reproduced, the usual cause is
        # cancellation, so retry with more working digits before giving up.
        ladder = (12, digits + 40, 3 * digits + 120)
        got = None
        for extra in ladder:
            try:
                current = attempt(extra)
            except EvaluationTimeout:
                if got is None:
                    raise
                break
            if got is not None and current["check"]["passed"] is None:
                break                    # out of time at the higher precision: keep the earlier, fully checked attempt
            got = current
            if got["check"]["passed"] is not False or got["be"].name == "float64":
                break
        be, check, warnings = got["be"], got["check"], got["warnings"]
        shown_digits = min(digits, be.digits)
        if check["passed"] is False:
            worst = check["max_relative_difference"]
            reliable = int(-math.log10(worst)) - 1 if 0 < worst < 1 else 0
            if reliable >= 6 and not self._check_all_points(plan, got, deadline, 10.0 ** -(reliable + 1)):
                reliable = 0             # fewer digits are trusted only when every chosen test point supports them
            if reliable < 6:
                raise Refused(f"the evaluator did not reproduce the test values on record for {id} "
                              f"(largest relative difference {worst}); no value is returned",
                              hint="evaluate from the record's text form, or report this to Stoodfast",
                              self_check=check)
            shown_digits = min(shown_digits, reliable)
            check["passed"] = True
            check["reduced_to_digits"] = reliable
            warnings.append(f"the evaluator reproduces the record's test values to about {reliable} digits only, "
                            f"so the value is shown to {shown_digits} digits")
        if check["passed"] is None and check.get("reason") == "timeout":
            raise EvaluationTimeout(f"{id} could not be checked against its test values in the time allowed "
                                    f"({check['note']}), so no value is returned",
                                    hint="allow more time (--time-limit on the command line)", self_check=check)
        if check["passed"] is None and check["of"]:
            raise Refused(f"{id} could not be checked against its test values ({check['note']}), so no value is returned",
                          self_check=check)
        if check["passed"] is None:
            warnings.append("this record carries no test values, so the result is not self-checked")

        entries, _f, _d = self._catalog_or_empty()
        acc = accuracy_of(record, entries.get(id))
        if key == "exact":
            form_accuracy = (accuracy_brief(acc) if acc["status"] in ("reported", "machine-checked")
                             else {"status": "exact", "status_label": "exact", "value": None, "value_text": "exact",
                                   "quote": "exact definition evaluated numerically to the digits shown"})
        else:
            form_accuracy = accuracy_brief(acc)
            form_accuracy["note"] = "the error of this formula against the exact definition, not of the arithmetic"
        value = got["value"]
        real = be.is_real(value)
        if not real:
            warnings.append("the result is complex")
        target = record.get("target") or {}
        mef = record.get("most_exact_formula") or {}
        solved = got["solved"]
        data = {
            "id": id, "title": record.get("title"),
            "form": "exact_definition" if key == "exact" else "most_exact_formula",
            "form_name": None if key == "exact" else mef.get("name"),
            "fingerprint": part.get("fingerprint"),
            "expression": (part.get("text") or {}).get("target") if isinstance(part.get("text"), dict) else None,
            "target": target or None,
            "value": be.to_text(value, shown_digits),
            "value_float": be.to_float(value) if real else None,
            "unit": target.get("unit"),
            "inputs": {n: str(inputs[n]) for n in got["user"]},
            "solved_parameter": ({"name": unknown, "value": be.to_text(solved["value"], min(shown_digits, 30)),
                                  "method": solved["method"]} if solved else None),
            "computed_inputs": ({n: be.to_text(v, min(shown_digits, 30)) for n, v in got["computed"].items()
                                 if n not in got["user"]} or None),
            "inputs_tied_by": (f"{', '.join(sorted(plan['input_fns']))} depend on {', '.join(plan['params'])} "
                               "through the record's exact definition") if plan["input_fns"] else None,
            "constants": got["constants"] or None,
            "digits": shown_digits, "backend": be.name,
            "accuracy": form_accuracy,
            "self_check": check,
            "warnings": warnings,
        }
        return ({k: v for k, v in data.items() if v is not None},
                self._citation(doc, record, part.get("fingerprint") or self._fingerprint(record)))

    @staticmethod
    def _fill_inputs(plan, input_runs, env) -> dict:
        """Compute the record's 'input:' functions (inputs that are functions of the
        parameters) into env, in whatever order their own arguments allow."""
        computed, pending = {}, dict(input_runs)
        for _ in range(len(pending) + 1):
            for n in [n for n in pending if all(a in env for a in plan["input_fns"][n].args)]:
                computed[n] = env[n] = pending.pop(n)({a: env[a] for a in plan["input_fns"][n].args})
        if pending:
            raise Refused("the record's input functions depend on each other in a way this client cannot order")
        return computed

    def _range_warnings(self, plan, env, record, key, be, warnings):
        ranges = {n: (info or {}).get("range") for n, info in plan["symbols"].items()}
        if key == "most_exact":
            for n, r in ((record.get("proven_error_bound") or {}).get("covers") or {}).items():
                if ranges.get(n) is None:
                    ranges[n] = r
        for n, r in ranges.items():
            if n in env and n not in plan["consts"] and isinstance(r, list) and len(r) == 2:
                try:
                    v = float(env[n])
                    if not (float(r[0]) <= v <= float(r[1])):
                        warnings.append(f"{n} = {be.to_text(env[n], 8)} is outside the record's stated range [{r[0]}, {r[1]}]"
                                        ": the stated accuracy does not cover this point")
                except (TypeError, ValueError, OverflowError):
                    pass

    def _solve_parameter(self, param, names, plan, input_runs, user, env, be, deadline) -> dict:
        """Find the parameter value at which the record's input function equals the
        value given. Only when the record states the parameter's range and the
        function crosses the wanted value exactly once on a 129-point scan of it."""
        rng = (plan["symbols"].get(param) or {}).get("range")
        if not (isinstance(rng, list) and len(rng) == 2):
            raise Refused(f"the record states no range for {param}, so it cannot be solved for",
                          hint=f"give {param} directly")
        name = names[0]
        wanted = user[name]
        lo, hi = be.from_float(float(rng[0])), be.from_float(float(rng[1]))

        def value_of(n, p):
            local = dict(env)
            local[param] = p
            return self._fill_inputs(plan, input_runs, local)[n]

        def g(p):
            return value_of(name, p) - wanted
        n = 128
        xs = [lo + (hi - lo) * i / n for i in range(n + 1)]
        gs = []
        for x in xs:
            deadline.check()
            gs.append(g(x))
        brackets = [(xs[i], xs[i + 1]) for i in range(n) if (gs[i] > 0) != (gs[i + 1] > 0) or gs[i] == 0]
        if gs[-1] == 0 and not brackets:
            brackets = [(xs[-2], xs[-1])]
        if not brackets:
            raise InvalidInput(f"{name} = {inputs_text(user[name], be)} is not reached anywhere on the record's range of "
                               f"{param} [{rng[0]}, {rng[1]}]", hint=f"check the unit of {name}, or give {param} directly")
        if len(brackets) > 1:
            raise Refused(f"{name} takes this value at more than one {param} in the record's range, so the answer "
                          "would be ambiguous", hint=f"give {param} directly")
        root = be.bisect(g, brackets[0][0], brackets[0][1])
        warnings = []
        for other in names[1:]:
            if be.rel_diff(value_of(other, root), user[other]) > 1e-6:
                warnings.append(f"{other} as given is not consistent with {name} (they are tied through {param})")
        return {"value": root, "warnings": warnings,
                "method": f"solved {name}({param}) = {name} on the record's range of {param} "
                          "(one crossing found on a 129-point scan)"}

    def _check_all_points(self, plan, got, deadline, tolerance: float) -> bool:
        """True when every chosen test point is reproduced to within ``tolerance`` (and none ran out of time)."""
        be = got["be"]
        tests = [t for t in (plan["part"].get("test_values") or []) if isinstance(t, dict) and isinstance(t.get("at"), dict)]
        n = len(tests)
        run_target = build(plan["target"], be)
        input_runs = {name: build(fn, be) for name, fn in plan["input_fns"].items()}
        for i in sorted({0, n // 4, n // 2, (3 * n) // 4, n - 1}):
            try:
                env = dict(got["const_values"])
                for k, v in tests[i]["at"].items():
                    env[k] = read_test_point(k, v, be)
                self._fill_inputs(plan, input_runs, env)
                value = run_target({a: env[a] for a in plan["target"].args})
                want = read_number("value", tests[i].get("value"), be)
            except StoodfastError:
                return False
            diff = be.rel_diff(value, want)
            if math.isnan(diff) or diff > tolerance:
                return False
        return True

    def _self_check(self, plan, run_target, input_runs, const_values, be, deadline, digits) -> dict:
        tests = [t for t in (plan["part"].get("test_values") or []) if isinstance(t, dict) and isinstance(t.get("at"), dict)]
        if not tests:
            return {"passed": None, "points": 0, "of": 0, "note": "no test values on record"}
        n = len(tests)
        picks = sorted({0, n // 4, n // 2, (3 * n) // 4, n - 1})
        tolerance = 1e-9 if be.name == "float64" else 10.0 ** -min(digits + 4, 24)
        worst, done, out_of_time = 0.0, 0, False
        for i in picks:
            t = tests[i]
            try:
                env = dict(const_values)
                for k, v in t["at"].items():
                    env[k] = read_test_point(k, v, be)
                self._fill_inputs(plan, input_runs, env)
                got = run_target({a: env[a] for a in plan["target"].args})
                want = read_number("value", t.get("value"), be)
            except EvaluationTimeout:
                out_of_time = True
                break
            except (InvalidInput, KeyError, Refused):
                continue
            diff = be.rel_diff(got, want)
            worst = max(worst, diff) if not math.isnan(diff) else float("inf")
            done += 1
            if worst > tolerance:
                break                                            # one miss settles it: no need to spend the rest of the time
        shown = float(f"{worst:.3g}")
        if done and worst > tolerance:
            return {"passed": False, "points": done, "of": n, "max_relative_difference": shown, "tolerance": tolerance}
        if out_of_time:
            # A check cut short proves nothing, however well the points reached agreed.
            return {"passed": None, "points": done, "of": n, "reason": "timeout",
                    "note": f"only {done} of {len(picks)} chosen test points could be checked in the time allowed"}
        if done == 0:
            return {"passed": None, "points": 0, "of": n, "reason": "unusable",
                    "note": "the record's test values could not be read"}
        return {"passed": True, "points": done, "of": n, "max_relative_difference": shown, "tolerance": tolerance}

    # ---- state ------------------------------------------------------------
    def info(self) -> dict:
        state = self.store.status()
        try:
            entries, fields, doc = self._catalog()
            state["formulas"] = len(entries)
            state["fields"] = len(fields)
            state["catalogue"] = {"url": doc.url, "retrieved": doc.retrieved, "origin": doc.origin, "sha256": doc.sha256}
        except StoodfastError as e:
            state["formulas"] = None
            state["catalogue_error"] = e.to_dict()
        state["constants"] = sorted(self._constants())
        state["spec_version"] = spec.load()["spec_version"]
        state["license"] = spec.load()["license"]
        state["actions"] = [a["name"] for a in spec.load()["actions"]]
        return state

    # ---- one entry point for every adapter --------------------------------
    def call(self, name: str, args: Optional[dict] = None) -> Result:
        """Run an action; raises StoodfastError on failure."""
        action = spec.action(name)
        if args is not None and not isinstance(args, dict):
            raise InvalidInput("arguments must be an object")
        clean = spec.validate_args(action["name"], dict(args or {}))
        data, cit = getattr(self, action["name"])(**clean)
        return Result(ok=True, action=action["name"], data=data, citation=cit, notice=spec.notice())

    def run(self, name: str, args: Optional[dict] = None) -> Result:
        """Run an action; never raises: failures come back as ok=false."""
        try:
            return self.call(name, args)
        except StoodfastError as e:
            return Result(ok=False, action=name, error=e.to_dict(), notice=spec.notice())
        except RecursionError:
            return Result(ok=False, action=name, error={"code": "refused", "message": "input nested too deeply"},
                          notice=spec.notice())
