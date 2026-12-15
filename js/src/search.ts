/**
 * Search over the catalogue with a simple, deterministic lexical ranking.
 * The same algorithm as python/src/stoodfast/index.py; spec/conformance.json
 * holds queries both must answer the same way.
 *
 * score(doc) = coverage * sum over query tokens t of idf(t) * sum over fields f of
 *              weight(f) * tf/(tf + 1)          (a prefix match counts as half a hit)
 *            + bonuses: exact id 100, exact title 50, exact alias 40, query is a phrase of
 *              the title 10; for a one-word query that is exactly a symbol of the formula 20
 *              (40 when it is the symbol the formula computes), 5 for a case-insensitive match.
 */
import type { Status } from "./types.ts";

const GREEK: Record<string, string> = {
  "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon", "ζ": "zeta", "η": "eta", "θ": "theta",
  "ι": "iota", "κ": "kappa", "λ": "lambda", "μ": "mu", "ν": "nu", "ξ": "xi", "π": "pi", "ρ": "rho", "σ": "sigma",
  "τ": "tau", "υ": "upsilon", "φ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega", "µ": "mu", "ϕ": "phi", "ϵ": "epsilon",
  "ς": "sigma",
};
const STOP = new Set("a an and are as at be by for from in is it its of on or that the this to with".split(" "));
const WEIGHTS: Record<string, number> = {
  id: 3.0, title: 5.0, alias: 4.0, quantity: 3.5, symbol: 2.0, computes: 2.0, field: 1.5, plain: 1.0, extra: 1.0,
};

const ASCII = /^[\x00-\x7f]*$/;

export function fold(text: string): string {
  if (ASCII.test(text)) return String(text).toLowerCase();        // the common case, and much the fastest
  let out = "";
  for (const ch of String(text)) {
    const low = ch.toLowerCase();
    out += GREEK[low] ? ` ${GREEK[low]} ` : low;
  }
  return out.normalize("NFKD").replace(/\p{M}/gu, "");
}

export function stem(token: string): string {
  return token.length > 3 && token.endsWith("s") && !token.endsWith("ss") ? token.slice(0, -1) : token;
}

export function tokens(text: string, keepStop = false): string[] {
  const found = fold(text).match(/[a-z0-9]+/g) ?? [];
  return found.filter((t) => keepStop || !STOP.has(t)).map(stem);
}

/**
 * The words of a query as the site's audit word index (claims/words.json) writes them: lower case,
 * accents removed, a number with dots kept whole (26.2.16). Words of one character and the commonest
 * function words are dropped.
 */
export function claimWords(text: string): string[] {
  return (fold(text).match(/[a-z0-9]+(?:\.[0-9]+)+|[a-z0-9]+/g) ?? []).filter((w) => w.length > 1 && !STOP.has(w));
}

/** 'r_{H}', 'r_H' and ' r_H ' compare equal; case is kept (R and r differ). */
export function symbolKey(symbol: string): string {
  return String(symbol).replace(/[\s{}\\$]/g, "");
}

export function looseSymbolKey(symbol: string): string {
  return fold(symbolKey(symbol)).replace(/[_ ]/g, "");
}

export function slug(text: string): string {
  return (fold(text).match(/[a-z0-9]+/g) ?? []).join("-");
}

export interface SearchDoc {
  title: string;
  computes: string;
  fields: string[];
  fieldNames: Record<string, string>;
  plain: string;
  aliases: string[];
  symbols: string[];
  quantity: string;
  extra: string;
  target: string;
  status: Status;
  statusBasis: string;
  errorText: string | null;
}

export interface SearchQuery {
  query?: string;
  field?: string;
  symbol?: string;
  quantity?: string;
  status?: string;
  limit?: number;
  offset?: number;
}

export interface SearchResult {
  total: number;
  ids: string[];
  scores: Record<string, number>;
  coverage: Record<string, number>;
  /** When nothing matches every word: the best formulas that match at least half of them. Never results. */
  near: { id: string; coverage: number; matched: string[]; missing: string[] }[];
  /** Query words that no formula carries. */
  unmatched: string[];
}

export class SearchIndex {
  readonly docs: Map<string, SearchDoc>;
  readonly n: number;
  /** token -> doc id -> field -> term frequency */
  readonly postings = new Map<string, Map<string, Record<string, number>>>();
  private titleNorm = new Map<string, string>();
  private aliasNorm = new Map<string, Set<string>>();
  private vocab: string[];

  constructor(docs: Map<string, SearchDoc>) {
    this.docs = docs;
    this.n = Math.max(1, docs.size);
    for (const [id, d] of docs) {
      const fields: Record<string, string[]> = {
        id: tokens(id.replace(/-/g, " ")),
        title: tokens(d.title),
        alias: d.aliases.flatMap((a) => tokens(a)),
        quantity: tokens(d.quantity),
        symbol: d.symbols.flatMap((s) => tokens(s)),
        computes: tokens(d.computes),
        field: d.fields.flatMap((f) => tokens(f)),
        plain: tokens(d.plain),
        extra: tokens(d.extra),
      };
      for (const [fname, toks] of Object.entries(fields)) {
        for (const t of toks) {
          let byDoc = this.postings.get(t);
          if (!byDoc) this.postings.set(t, (byDoc = new Map()));
          let slot = byDoc.get(id);
          if (!slot) byDoc.set(id, (slot = {}));
          slot[fname] = (slot[fname] ?? 0) + 1;
        }
      }
      this.titleNorm.set(id, tokens(d.title, true).join(" "));
      this.aliasNorm.set(id, new Set(d.aliases.map((a) => tokens(a, true).join(" "))));
    }
    this.vocab = [...this.postings.keys()].sort();
  }

  df(token: string): number {
    return this.postings.get(token)?.size ?? 0;
  }

  idf(token: string): number {
    const df = this.df(token);
    return Math.log(1.0 + (this.n - df + 0.5) / (df + 0.5));
  }

  private prefixTokens(token: string): string[] {
    if (token.length < 4) return [];
    let lo = 0, hi = this.vocab.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (this.vocab[mid] < token) lo = mid + 1; else hi = mid;
    }
    const out: string[] = [];
    for (let i = lo; i < this.vocab.length && this.vocab[i].startsWith(token) && out.length < 50; i++) {
      if (this.vocab[i] !== token) out.push(this.vocab[i]);
    }
    return out;
  }

  search(q: SearchQuery): SearchResult {
    const query = q.query ?? "";
    const limit = q.limit ?? 10, offset = q.offset ?? 0;
    let candidates = [...this.docs.keys()];
    if (q.field) {
      const want = slug(q.field);
      candidates = candidates.filter((i) => {
        const d = this.docs.get(i)!;
        return d.fields.some((f) => slug(f) === want || slug(d.fieldNames[f] ?? f) === want);
      });
    }
    if (q.symbol) {
      const exact = symbolKey(q.symbol), loose = looseSymbolKey(q.symbol);
      const hits = candidates.filter((i) => this.docs.get(i)!.symbols.some((s) => symbolKey(s) === exact));
      candidates = hits.length ? hits : candidates.filter((i) => this.docs.get(i)!.symbols.some((s) => looseSymbolKey(s) === loose));
    }
    if (q.quantity) {
      const want = tokens(q.quantity);
      candidates = candidates.filter((i) => {
        const d = this.docs.get(i)!;
        const have = new Set(tokens([d.quantity, d.computes, d.title].join(" ")));
        return want.every((t) => have.has(t));
      });
    }
    if (q.status) candidates = candidates.filter((i) => this.docs.get(i)!.status === q.status);
    const allowed = new Set(candidates);

    const qTokens = [...new Set(tokens(query))];
    const scores = new Map<string, number>();
    const matched = new Map<string, Set<string>>();
    const whole = new Map<string, Set<string>>();         // words matched as whole words: only these make a result
    const named = new Set<string>();                      // the whole query is the id, the title, a name or a symbol
    const coverage = new Map<string, number>();
    const fieldScore = (perField: Record<string, number>) =>
      Object.entries(perField).reduce((sum, [f, tf]) => sum + WEIGHTS[f] * tf / (tf + 1.0), 0);
    const markIn = (map: Map<string, Set<string>>, id: string, ts: string[]) => {
      let set = map.get(id);
      if (!set) map.set(id, (set = new Set()));
      for (const t of ts) set.add(t);
    };
    const mark = (id: string, ...ts: string[]) => markIn(matched, id, ts);
    const markWhole = (id: string, ...ts: string[]) => { markIn(matched, id, ts); markIn(whole, id, ts); };
    let ranked: string[];
    if (qTokens.length) {
      for (const t of qTokens) {
        const weight = this.idf(t);
        const seen = new Set<string>();
        for (const [id, perField] of this.postings.get(t) ?? []) {
          if (!allowed.has(id)) continue;
          scores.set(id, (scores.get(id) ?? 0) + weight * fieldScore(perField));
          markWhole(id, t);
          seen.add(id);
        }
        for (const pt of this.prefixTokens(t)) {
          for (const [id, perField] of this.postings.get(pt)!) {
            if (!allowed.has(id) || seen.has(id)) continue;
            scores.set(id, (scores.get(id) ?? 0) + 0.5 * weight * fieldScore(perField));
            mark(id, t);
            seen.add(id);
          }
        }
      }
      // "black body" also finds "blackbody": an adjacent pair joined counts for both words
      for (let k = 0; k + 1 < qTokens.length; k++) {
        const a = qTokens[k], b = qTokens[k + 1], joined = a + b;
        const weight = this.idf(joined);
        for (const [id, perField] of this.postings.get(joined) ?? []) {
          if (!allowed.has(id)) continue;
          scores.set(id, (scores.get(id) ?? 0) + weight * fieldScore(perField));
          markWhole(id, a, b);
        }
      }
      for (const [id, s] of scores) {
        const c = matched.get(id)!.size / qTokens.length;
        coverage.set(id, c);
        scores.set(id, s * (0.3 + 0.7 * c) ** 2);
      }
      const qNorm = tokens(query, true).join(" ");
      const qSlug = slug(query);
      const qSym = symbolKey(query), qLoose = looseSymbolKey(query);
      const single = query.trim().split(/\s+/).length === 1;
      for (const id of candidates) {
        let bonus = 0;
        const d = this.docs.get(id)!;
        if (id === qSlug || id === query.trim()) { bonus += 100; named.add(id); }
        const title = this.titleNorm.get(id)!;
        if (qNorm && title === qNorm) { bonus += 50; named.add(id); }
        else if (qNorm && qTokens.length > 1 && ` ${title} `.includes(` ${qNorm} `)) bonus += 10;
        if (qNorm && this.aliasNorm.get(id)!.has(qNorm)) { bonus += 40; named.add(id); }
        if (single) {
          if (d.symbols.some((s) => symbolKey(s) === qSym)) { bonus += d.target === qSym ? 40 : 20; named.add(id); }
          else if (d.symbols.some((s) => looseSymbolKey(s) === qLoose)) bonus += 5;
        }
        if (bonus) scores.set(id, (scores.get(id) ?? 0) + bonus);
      }
      ranked = [...scores.keys()].sort((x, y) => (scores.get(y)! - scores.get(x)!) || (x < y ? -1 : x > y ? 1 : 0));
    } else {
      ranked = query.trim() ? [] : candidates.sort();     // a query of function words only names nothing
    }
    // A result carries every word of the query as a whole word, or is named by the whole query. A formula that
    // carries only some of the words, or only the beginning of a word, is never a result.
    const round = (x: number, places: number) => Math.round(x * 10 ** places) / 10 ** places;
    const isFull = (id: string) => named.has(id) || (whole.get(id)?.size ?? 0) === qTokens.length;
    const order = ranked;
    if (qTokens.length) {
      ranked = order.filter(isFull);
      for (const id of ranked) coverage.set(id, 1);
    }
    const near = !qTokens.length || ranked.length ? [] : order.filter((id) => (coverage.get(id) ?? 0) >= 0.5).slice(0, 5).map((id) => {
      const have = matched.get(id) ?? new Set<string>();
      return { id, coverage: round(coverage.get(id) ?? 0, 3), matched: qTokens.filter((t) => have.has(t)), missing: qTokens.filter((t) => !have.has(t)) };
    });
    const unmatched = ranked.length ? [] : qTokens.filter((t) => !this.postings.has(t));
    const page = ranked.slice(offset, offset + limit);
    return {
      total: ranked.length,
      ids: page,
      scores: Object.fromEntries(page.map((i) => [i, round(scores.get(i) ?? 0, 4)])),
      coverage: Object.fromEntries(page.map((i) => [i, round(coverage.get(i) ?? (qTokens.length ? 0 : 1), 3)])),
      near,
      unmatched,
    };
  }
}

/**
 * Read an alias / symbol / quantity index whatever its exact shape (the site is
 * adding these files; their layout is not fixed yet). Accepted: {key: [ids]},
 * {key: id}, {key: {ids: [...]}}, {"<wrapper>": {...}}, [{symbol|alias|quantity|name|term|key, ...ids...}],
 * and the inverse {id: [keys]}. Only ids that exist in the catalogue are kept.
 */
export function normalizeSiteIndex(value: unknown, knownIds: Set<string>): Record<string, string[]> {
  const out: Record<string, string[]> = Object.create(null);
  const KEY_FIELDS = ["symbol", "alias", "quantity", "name", "term", "key"];
  const idsIn = (v: unknown, depth = 0): string[] => {
    if (typeof v === "string") return knownIds.has(v) ? [v] : [];
    if (depth > 3 || v === null || typeof v !== "object") return [];
    if (Array.isArray(v)) return v.slice(0, 5000).flatMap((x) => idsIn(x, depth + 1));
    const found = Object.keys(v).filter((k) => knownIds.has(k));
    return found.concat(Object.values(v).slice(0, 5000).flatMap((x) => idsIn(x, depth + 1)));
  };
  const stringsIn = (v: unknown, depth = 0): string[] => {
    if (typeof v === "string") return v && v.length <= 200 && !knownIds.has(v) ? [v] : [];
    if (depth > 2 || v === null || typeof v !== "object") return [];
    if (Array.isArray(v)) return v.slice(0, 500).flatMap((x) => stringsIn(x, depth + 1));
    return ["alias", "aliases", "symbol", "symbols", "name", "names", "quantity", "quantities"]
      .filter((k) => k in (v as object)).flatMap((k) => stringsIn((v as any)[k], depth + 1));
  };
  const add = (key: unknown, ids: string[]) => {
    if (typeof key !== "string" || !key || key.length > 200 || !ids.length) return;
    const slot = (out[key] ??= []);
    for (const i of ids) if (!slot.includes(i)) slot.push(i);
  };
  const take = (container: unknown) => {
    if (Array.isArray(container)) {
      for (const item of container.slice(0, 100_000)) {
        if (item === null || typeof item !== "object" || Array.isArray(item)) continue;
        const keyField = KEY_FIELDS.find((k) => typeof (item as any)[k] === "string");
        if (!keyField) continue;
        const rest = Object.fromEntries(Object.entries(item).filter(([k]) => !KEY_FIELDS.includes(k)));
        add((item as any)[keyField], idsIn(rest));
      }
    } else if (container !== null && typeof container === "object") {
      const keys = Object.keys(container);
      if (keys.length && keys.filter((k) => knownIds.has(k)).length >= Math.max(1, Math.floor(keys.length / 2))) {
        for (const [k, v] of Object.entries(container)) {
          if (knownIds.has(k)) for (const s of stringsIn(v)) add(s, [k]);
        }
        return;
      }
      for (const [k, v] of Object.entries(container)) add(k, idsIn(v));
    }
  };
  if (value !== null && typeof value === "object" && !Array.isArray(value)) {
    const wrapped = Object.entries(value)
      .filter(([k, v]) => ["symbols", "aliases", "quantities", "index", "entries", "items", "data", "terms"].includes(k) && v !== null && typeof v === "object")
      .map(([, v]) => v);
    if (wrapped.length) wrapped.forEach(take); else take(value);
  } else {
    take(value);
  }
  return { ...out };
}
