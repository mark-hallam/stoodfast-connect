"""Search over the catalogue with a simple, deterministic lexical ranking.

The same algorithm is implemented in the TypeScript package (js/src/search.ts);
spec/conformance.json holds queries both must answer the same way.

score(doc) = coverage * sum over query tokens t of idf(t) * sum over fields f of
             weight(f) * tf/(tf + 1)          (a prefix match counts as half a hit)
           + bonuses: exact id 100, exact title 50, exact alias 40, query is a phrase of
             the title 10; for a one-word query that is exactly a symbol of the formula 20
             (40 when it is the symbol the formula computes), 5 for a case-insensitive match.
"""
from __future__ import annotations

import math
import re
import unicodedata
from typing import Iterable, Optional

GREEK = {"α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon", "ζ": "zeta", "η": "eta",
         "θ": "theta", "ι": "iota", "κ": "kappa", "λ": "lambda", "μ": "mu", "ν": "nu", "ξ": "xi", "π": "pi",
         "ρ": "rho", "σ": "sigma", "τ": "tau", "υ": "upsilon", "φ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega",
         "µ": "mu", "ϕ": "phi", "ϵ": "epsilon", "ς": "sigma"}
STOP = frozenset("a an and are as at be by for from in is it its of on or that the this to with".split())
WEIGHTS = {"id": 3.0, "title": 5.0, "alias": 4.0, "quantity": 3.5, "symbol": 2.0, "computes": 2.0,
           "field": 1.5, "plain": 1.0, "extra": 1.0}
_TOKEN = re.compile(r"[a-z0-9]+")


def fold(text: str) -> str:
    """Lower-case, spell Greek letters out, strip accents."""
    out = []
    for ch in str(text):
        low = ch.lower()
        if low in GREEK:
            out.append(" " + GREEK[low] + " ")
        else:
            out.append(low)
    decomposed = unicodedata.normalize("NFKD", "".join(out))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def stem(token: str) -> str:
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def tokens(text: str, keep_stop: bool = False) -> list:
    return [stem(t) for t in _TOKEN.findall(fold(text)) if keep_stop or t not in STOP]


_CLAIM_WORD = re.compile(r"[a-z0-9]+(?:\.[0-9]+)+|[a-z0-9]+")


def claim_words(text: str) -> list:
    """The words of a query as the site's audit word index (claims/words.json) writes them:
    lower case, accents removed, a number with dots kept whole (26.2.16). Words of one
    character and the commonest function words are dropped."""
    return [w for w in _CLAIM_WORD.findall(fold(text)) if len(w) > 1 and w not in STOP]


def site_name(text: str) -> str:
    """A name as the site's name and word indexes write it: lower case, accents removed, anything that
    is not a letter or digit becomes a space."""
    return " ".join(_TOKEN.findall(fold(text)))


def empty_search_note(had_query: bool, near: bool) -> str:
    """What an empty search says. A fact about the library, in plain words."""
    if not had_query:
        return "No formula in the Stoodfast library matches these filters."
    return ("Not in the Stoodfast library: no formula matches every word of the query."
            + (" near_matches lists formulas that match some of the words; they are not results and may be unrelated."
               if near else ""))


def symbol_key(symbol: str) -> str:
    """'r_{H}', 'r_H' and '\\\\r_H ' compare equal; case is kept (R and r differ)."""
    return re.sub(r"[\s{}\\$]", "", str(symbol))


def loose_symbol_key(symbol: str) -> str:
    return fold(symbol_key(symbol)).replace("_", "").replace(" ", "")


def slug(text: str) -> str:
    return "-".join(_TOKEN.findall(fold(text)))


class SearchIndex:
    """docs: id -> {"title", "computes", "fields", "plain", "aliases", "symbols", "quantity", "extra", ...}."""

    def __init__(self, docs: dict, names: Optional[dict] = None):
        self.docs = docs
        self.names = names or {}             # the site's name index: normalised name -> ids, best first
        self.n = max(1, len(docs))
        self.postings: dict = {}             # token -> {doc id -> {field: tf}}
        self.title_norm: dict = {}
        self.alias_norm: dict = {}
        for doc_id, d in docs.items():
            fields = {
                "id": tokens(doc_id.replace("-", " ")),
                "title": tokens(d.get("title", "")),
                "alias": [t for a in d.get("aliases") or [] for t in tokens(a)],
                "quantity": tokens(d.get("quantity", "")),
                "symbol": [t for s in d.get("symbols") or [] for t in tokens(s)],
                "computes": tokens(d.get("computes", "")),
                "field": [t for f in d.get("fields") or [] for t in tokens(f)],
                "plain": tokens(d.get("plain", "")),
                "extra": tokens(d.get("extra", "")),
            }
            for fname, toks in fields.items():
                for t in toks:
                    slot = self.postings.setdefault(t, {}).setdefault(doc_id, {})
                    slot[fname] = slot.get(fname, 0) + 1
            self.title_norm[doc_id] = " ".join(tokens(d.get("title", ""), keep_stop=True))
            self.alias_norm[doc_id] = {" ".join(tokens(a, keep_stop=True)) for a in d.get("aliases") or []}
        self.vocab = sorted(self.postings)

    def idf(self, token: str) -> float:
        df = len(self.postings.get(token, ()))
        return math.log(1.0 + (self.n - df + 0.5) / (df + 0.5))

    def _prefix_tokens(self, token: str) -> list:
        if len(token) < 4:
            return []
        import bisect
        i = bisect.bisect_left(self.vocab, token)
        out = []
        while i < len(self.vocab) and self.vocab[i].startswith(token):
            if self.vocab[i] != token:
                out.append(self.vocab[i])
            i += 1
            if len(out) >= 50:
                break
        return out

    def search(self, query: str = "", field: Optional[str] = None, symbol: Optional[str] = None,
               quantity: Optional[str] = None, status: Optional[str] = None,
               limit: int = 10, offset: int = 0) -> dict:
        candidates: Iterable = self.docs
        if field:
            want = slug(field)
            candidates = [i for i in candidates if any(
                slug(f) == want or slug(n) == want for f, n in self._field_names(i))]
        if symbol:
            exact, loose = symbol_key(symbol), loose_symbol_key(symbol)
            hits = [i for i in candidates if any(symbol_key(s) == exact for s in self.docs[i].get("symbols") or [])]
            candidates = hits or [i for i in candidates if any(
                loose_symbol_key(s) == loose for s in self.docs[i].get("symbols") or [])]
        if quantity:
            want_q = set(tokens(quantity))
            candidates = [i for i in candidates if want_q <= set(
                tokens(" ".join([self.docs[i].get("quantity", ""), self.docs[i].get("computes", ""),
                                 self.docs[i].get("title", "")])))]
        if status:
            candidates = [i for i in candidates if self.docs[i].get("status") == status]
        candidates = list(candidates)
        allowed = set(candidates)

        q_tokens = list(dict.fromkeys(tokens(query or "")))
        scores: dict = {}
        matched: dict = {}
        whole: dict = {}                 # words matched as whole words: only these make a result
        named_ids: set = set()           # the whole query is the id, the title, a name or a symbol
        coverage: dict = {}
        if q_tokens:
            for t in q_tokens:
                weight = self.idf(t)
                seen = set()
                for doc_id, per_field in self.postings.get(t, {}).items():
                    if doc_id not in allowed:
                        continue
                    s = sum(WEIGHTS[f] * tf / (tf + 1.0) for f, tf in per_field.items())
                    scores[doc_id] = scores.get(doc_id, 0.0) + weight * s
                    matched.setdefault(doc_id, set()).add(t)
                    whole.setdefault(doc_id, set()).add(t)
                    seen.add(doc_id)
                for pt in self._prefix_tokens(t):
                    for doc_id, per_field in self.postings[pt].items():
                        if doc_id not in allowed or doc_id in seen:
                            continue
                        s = sum(WEIGHTS[f] * tf / (tf + 1.0) for f, tf in per_field.items())
                        scores[doc_id] = scores.get(doc_id, 0.0) + 0.5 * weight * s
                        matched.setdefault(doc_id, set()).add(t)
                        seen.add(doc_id)
            # "black body" also finds "blackbody": an adjacent pair joined counts for both words
            for a, b in zip(q_tokens, q_tokens[1:]):
                joined = a + b
                weight = self.idf(joined)
                for doc_id, per_field in self.postings.get(joined, {}).items():
                    if doc_id not in allowed:
                        continue
                    s = sum(WEIGHTS[f] * tf / (tf + 1.0) for f, tf in per_field.items())
                    scores[doc_id] = scores.get(doc_id, 0.0) + weight * s
                    matched.setdefault(doc_id, set()).update((a, b))
                    whole.setdefault(doc_id, set()).update((a, b))
            for doc_id in list(scores):
                coverage[doc_id] = len(matched[doc_id]) / len(q_tokens)
                scores[doc_id] *= (0.3 + 0.7 * coverage[doc_id]) ** 2
            # exact matches
            q_norm = " ".join(tokens(query, keep_stop=True))
            q_slug = slug(query)
            q_sym, q_loose = symbol_key(query), loose_symbol_key(query)
            q_name = " ".join(_TOKEN.findall(fold(query)))                 # as the site's name index writes names
            # the whole query as a name; failing that, its words run together ("black body" is listed as "blackbody")
            named = [i for i in (self.names.get(q_name) or self.names.get(query.strip().lower())
                                 or self.names.get(q_name.replace(" ", "")) or []) if i in allowed]
            single = len(query.split()) == 1
            for doc_id in candidates:
                bonus = 0.0
                if doc_id == q_slug or doc_id == query.strip():
                    bonus += 100.0
                    named_ids.add(doc_id)
                if q_norm and self.title_norm[doc_id] == q_norm:
                    bonus += 50.0
                    named_ids.add(doc_id)
                elif q_norm and len(q_tokens) > 1 and (" " + q_norm + " ") in (" " + self.title_norm[doc_id] + " "):
                    bonus += 10.0
                if q_norm and q_norm in self.alias_norm[doc_id]:
                    bonus += 40.0
                    named_ids.add(doc_id)
                if doc_id in named:
                    bonus += 40.0 + (10.0 if named[0] == doc_id else 0.0)
                    matched.setdefault(doc_id, set()).update(q_tokens)
                    coverage[doc_id] = 1.0
                    named_ids.add(doc_id)
                if single:
                    syms = self.docs[doc_id].get("symbols") or []
                    if any(symbol_key(s) == q_sym for s in syms):
                        bonus += 40.0 if self.docs[doc_id].get("target") == q_sym else 20.0
                        named_ids.add(doc_id)
                    elif any(loose_symbol_key(s) == q_loose for s in syms):
                        bonus += 5.0
                if bonus:
                    scores[doc_id] = scores.get(doc_id, 0.0) + bonus
            ranked = sorted(scores, key=lambda i: (-scores[i], i))
        else:
            ranked = [] if (query or "").strip() else sorted(candidates)   # a query of function words only names nothing
        # A result carries every word of the query as a whole word, or is named by the whole query. A formula that
        # carries only some of the words, or only the beginning of a word, is never a result.
        order = ranked
        if q_tokens:
            ranked = [i for i in order if i in named_ids or len(whole.get(i, ())) == len(q_tokens)]
            for i in ranked:
                coverage[i] = 1.0
        near = []
        if q_tokens and not ranked:
            for i in [i for i in order if coverage.get(i, 0.0) >= 0.5][:5]:
                have = matched.get(i, set())
                near.append({"id": i, "coverage": round(coverage.get(i, 0.0), 3),
                             "matched": [t for t in q_tokens if t in have], "missing": [t for t in q_tokens if t not in have]})
        unmatched = [] if ranked else [t for t in q_tokens if t not in self.postings]
        page = ranked[offset: offset + limit]
        return {"total": len(ranked), "ids": page,
                "scores": {i: round(scores.get(i, 0.0), 4) for i in page},
                "coverage": {i: round(coverage.get(i, 1.0 if not q_tokens else 0.0), 3) for i in page},
                "near": near, "unmatched": unmatched}

    def _field_names(self, doc_id: str):
        d = self.docs[doc_id]
        names = d.get("field_names") or {}
        return [(f, names.get(f, f)) for f in d.get("fields") or []]


def normalize_site_index(value, known_ids: set) -> dict:
    """Read an alias / symbol / quantity index whatever its exact shape.

    The site is adding these files; their layout is not fixed yet. Accepted:
    {key: [ids]}, {key: id}, {key: {"ids": [...]}}, {"<wrapper>": {...}},
    [{"symbol"|"alias"|"quantity"|"name"|"term"|"key": key, ... ids ...}], and
    the inverse {id: [keys]}. Only ids that exist in the catalogue are kept.
    Returns {key: [ids]}.
    """
    out: dict = {}

    def ids_in(v, depth=0) -> list:
        if isinstance(v, str):
            return [v] if v in known_ids else []
        if depth > 3:
            return []
        if isinstance(v, list):
            return [i for x in v[:5000] for i in ids_in(x, depth + 1)]
        if isinstance(v, dict):
            found = [k for k in v if k in known_ids]
            return found + [i for x in list(v.values())[:5000] for i in ids_in(x, depth + 1)]
        return []

    def strings_in(v, depth=0) -> list:
        if isinstance(v, str):
            return [v] if v and len(v) <= 200 and v not in known_ids else []
        if depth > 2:
            return []
        if isinstance(v, list):
            return [s for x in v[:500] for s in strings_in(x, depth + 1)]
        if isinstance(v, dict):
            return [s for k in ("alias", "aliases", "symbol", "symbols", "name", "names", "quantity", "quantities")
                    if k in v for s in strings_in(v[k], depth + 1)]
        return []

    def add(key, ids):
        if isinstance(key, str) and key and len(key) <= 200 and ids:
            slot = out.setdefault(key, [])
            for i in ids:
                if i not in slot:
                    slot.append(i)

    def take(container):
        if isinstance(container, dict):
            keys = list(container)
            if keys and sum(1 for k in keys if k in known_ids) >= max(1, len(keys) // 2):
                for k, v in container.items():                  # inverse: id -> keys
                    if k in known_ids:
                        for s in strings_in(v):
                            add(s, [k])
                return
            for k, v in container.items():
                add(k, ids_in(v))
        elif isinstance(container, list):
            for item in container[:100_000]:
                if isinstance(item, dict):
                    key = next((item[k] for k in ("symbol", "alias", "quantity", "name", "term", "key")
                                if isinstance(item.get(k), str)), None)
                    add(key, ids_in({k: v for k, v in item.items()
                                     if k not in ("symbol", "alias", "quantity", "name", "term", "key")}))

    if isinstance(value, dict):
        wrapped = [v for k, v in value.items()
                   if k in ("symbols", "aliases", "quantities", "index", "entries", "items", "data", "terms")
                   and isinstance(v, (dict, list))]
        if wrapped:
            for w in wrapped:
                take(w)
        else:
            take(value)
    else:
        take(value)
    return out
