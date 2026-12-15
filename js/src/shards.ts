/**
 * The site's own small index files ("shards"), read on demand: names (aliases), words
 * (keywords), symbols, fields and the title lists. Each is under 15 kB, or split into parts
 * under 15 kB that it lists, so a search costs a handful of small fetches and never a large
 * download or a large parse. This is what lets the hosted connector answer inside a small
 * processor-time budget. The recipe is the site's formulas/lookup.json.
 */
import { fold, symbolKey } from "./search.ts";
import type { Store } from "./store.ts";
import type { Dict } from "./types.ts";

const PART_NAME = /^[a-z0-9][a-z0-9-]{0,127}\.[0-9]{1,3}\.json$/;
const GREEK_UPPER: Record<string, string> = { "Γ": "Gamma", "Δ": "Delta", "Θ": "Theta", "Λ": "Lambda", "Ξ": "Xi", "Π": "Pi", "Σ": "Sigma", "Φ": "Phi", "Ψ": "Psi", "Ω": "Omega" };
const GREEK_LOWER: Record<string, string> = {
  "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon", "ζ": "zeta", "η": "eta", "θ": "theta", "ι": "iota",
  "κ": "kappa", "λ": "lambda", "μ": "mu", "ν": "nu", "ξ": "xi", "π": "pi", "ρ": "rho", "σ": "sigma", "τ": "tau", "υ": "upsilon",
  "φ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega", "µ": "mu",
};

/** A name as the site's name index writes it: lower case, accents removed, anything that is not a letter or digit becomes a space. */
export function siteName(text: string): string {
  return (fold(text).match(/[a-z0-9]+/g) ?? []).join(" ");
}

/** A symbol as the site's symbol index writes it: plain letters, Greek spelled out, case kept. */
export function siteSymbol(symbol: string): string {
  let out = "";
  for (const ch of symbolKey(symbol)) out += GREEK_UPPER[ch] ?? GREEK_LOWER[ch] ?? ch;
  return out;
}

export interface SymbolUse { symbol: string; id: string; role: string; meaning: string; unit: string }
export interface TitleRow { title: string; id: string; status: string; text: string | null; computes?: string }

export class SiteShards {
  private store: Store;
  private ready?: Promise<boolean>;

  constructor(store: Store) {
    this.store = store;
  }

  /** True when the site serves the index files (decided once, then remembered with the store's cache). */
  available(): Promise<boolean> {
    return (this.ready ??= this.store.json<Dict>("formulas/keywords/index.json")
      .then((index) => !!index && Array.isArray(index.shards))
      .catch(() => false));
  }

  /** The containers under `field` in a shard file and in those of its parts whose from-to range can hold `key` (all parts when key is null). */
  private async containers(dir: string, shard: string, key: string | null, field: string): Promise<any[]> {
    if (!/^[a-z0-9][a-z0-9-]{0,127}$/.test(shard)) return [];
    const main = await this.store.json<Dict>(`formulas/${dir}/${shard}.json`);
    if (!main || typeof main !== "object") return [];
    const out: any[] = [];
    if (main[field] && typeof main[field] === "object") out.push(main[field]);
    if (Array.isArray(main.parts)) {
      const wanted = main.parts.filter((p: Dict) => p && (key === null || (String(p.from) <= key && key <= String(p.to))));
      const loaded = await Promise.all(wanted.slice(0, 12).map((p: Dict) => {
        const name = String(p.url ?? "").split("/").pop() ?? "";
        return PART_NAME.test(name) ? this.store.json<Dict>(`formulas/${dir}/${name}`) : Promise.resolve(null);
      }));
      for (const doc of loaded) if (doc && doc[field] && typeof doc[field] === "object") out.push(doc[field]);
    }
    return out;
  }

  /**
   * A file that may be split: the containers under `field` in the file itself and in the parts it lists
   * (`<name>.1.json`, `<name>.2.json`, ... beside it). keys: read only the parts whose from-to range can hold
   * one of them (null: every part). main is null when the site has no such file.
   */
  async splitFile(path: string, field: string, keys: string[] | null): Promise<{ containers: any[]; main: Dict | null }> {
    const main = await this.store.json<Dict>(path);
    if (!main || typeof main !== "object" || Array.isArray(main)) return { containers: [], main: null };
    const containers: any[] = [];
    if (main[field] && typeof main[field] === "object") containers.push(main[field]);
    const slash = path.lastIndexOf("/");
    const folder = path.slice(0, slash), stem = path.slice(slash + 1, -".json".length);
    const wanted = (Array.isArray(main.parts) ? main.parts : []).filter((p: Dict) => {
      if (!p || typeof p !== "object") return false;
      const name = String(p.url ?? "").split("/").pop() ?? "";
      if (!name.startsWith(stem + ".") || !/^\.[0-9]{1,3}\.json$/.test(name.slice(stem.length))) return false;
      return keys === null || keys.some((k) => String(p.from) <= k && k <= String(p.to));
    });
    const loaded = await Promise.all(wanted.slice(0, 40).map((p: Dict) => this.store.json<Dict>(`${folder}/${String(p.url).split("/").pop()}`)));
    for (const doc of loaded) if (doc && doc[field] && typeof doc[field] === "object") containers.push(doc[field]);
    return { containers, main };
  }

  private static ids(value: unknown): string[] {
    return Array.isArray(value) ? value.filter((x): x is string => typeof x === "string" && /^[a-z0-9][a-z0-9-]{0,127}$/.test(x)) : [];
  }

  /** Formula ids the site's name index gives for a name (already normalised), best first. */
  async names(name: string): Promise<string[]> {
    const shard = name.replace(/[^a-z0-9]/g, "").slice(0, 2);      // the file is named by the first two letters or digits
    if (!/^[a-z0-9]{2}$/.test(shard)) return [];
    for (const c of await this.containers("aliases", shard, name, "names")) {
      if (Object.prototype.hasOwnProperty.call(c, name)) return SiteShards.ids(c[name]);
    }
    return [];
  }

  /** Formula ids the site's word index gives for one word (lower case, three letters or more), title matches first. */
  async words(word: string): Promise<string[]> {
    if (!/^[a-z0-9]{3,64}$/.test(word)) return [];
    for (const c of await this.containers("keywords", word.slice(0, 2), word, "words")) {
      if (Object.prototype.hasOwnProperty.call(c, word)) return SiteShards.ids(c[word]);
    }
    return [];
  }

  /** Every use of a symbol, written exactly (T and t differ). */
  async symbolUses(symbol: string): Promise<SymbolUse[]> {
    const sym = siteSymbol(symbol);
    const shard = sym.slice(0, 1).toLowerCase();
    if (!/^[a-z]$/.test(shard) || sym.length > 64) return [];
    const out: SymbolUse[] = [];
    for (const rows of await this.containers("symbols", shard, sym, "uses")) {
      if (!Array.isArray(rows)) continue;
      for (const r of rows) {
        if (Array.isArray(r) && r[0] === sym && typeof r[1] === "string") {
          out.push({ symbol: sym, id: r[1], role: String(r[2] ?? ""), meaning: String(r[3] ?? ""), unit: String(r[4] ?? "") });
        }
      }
    }
    return out;
  }

  /** The formulas of one field, or null when the site has no such field. Rows carry title, status and what the formula computes. */
  async fieldRows(field: string): Promise<TitleRow[] | null> {
    const want = (fold(field).match(/[a-z0-9]+/g) ?? []).join("-");
    const index = await this.store.json<Dict>("formulas/fields/index.json");
    const fields: Dict = index?.fields ?? {};
    const norm = (x: unknown) => (fold(String(x ?? "")).match(/[a-z0-9]+/g) ?? []).join("-");
    const slug = Object.keys(fields).find((k) => k === want || norm(fields[k]?.field) === want || norm(fields[k]?.name) === want);
    if (!slug) return null;
    const out: TitleRow[] = [];
    for (const rows of await this.containers("fields", slug, null, "formulas")) {
      if (!Array.isArray(rows)) continue;
      for (const r of rows) {
        if (Array.isArray(r) && typeof r[1] === "string") out.push({ title: String(r[0]), id: r[1], status: String(r[2] ?? ""), text: r[3] ?? null, computes: String(r[4] ?? "") });
      }
    }
    return out;
  }

  /** Every formula with its title and accuracy status, from the title lists (about 30 small files). */
  async allTitles(): Promise<TitleRow[]> {
    const index = await this.store.json<Dict>("formulas/alpha/index.json");
    const letters = Object.keys(index?.shards ?? {}).filter((k) => /^[a-z0-9]$/.test(k));
    const groups = await Promise.all(letters.map((letter) => this.containers("alpha", letter, null, "by_title")));
    const out: TitleRow[] = [];
    for (const group of groups) {
      for (const rows of group) {
        if (!Array.isArray(rows)) continue;
        for (const r of rows) if (Array.isArray(r) && typeof r[1] === "string") out.push({ title: String(r[0]), id: r[1], status: String(r[2] ?? ""), text: r[3] ?? null });
      }
    }
    return out;
  }
}

/**
 * What a search result shows of a record (title, what it computes, fields, page, accuracy), read without parsing the
 * whole record: the site writes one top-level key per line, so each wanted value is cut out and parsed on its own
 * (about a kilobyte instead of the 15 to 60 kB of the record). Returns null if the text is not laid out that way;
 * the caller then parses the whole record. The id is checked, so a wrong file is never shown under another name.
 */
export function recordCard(text: string, id: string): Dict | null {
  const cut = (key: string): unknown => {
    const mark = `\n "${key}": `;
    const at = text.indexOf(mark);
    if (at < 0) return undefined;
    const from = at + mark.length;
    let to = text.indexOf('\n "', from);                           // the next top-level key
    if (to < 0) to = text.lastIndexOf("\n}");
    if (to < 0) return undefined;
    let raw = text.slice(from, to).trimEnd();
    if (raw.endsWith(",")) raw = raw.slice(0, -1);
    return JSON.parse(raw);
  };
  try {
    if (!text.startsWith("{\n ")) return null;
    const card: Dict = { id: cut("id"), title: cut("title"), computes: cut("computes"), fields: cut("fields"), page: cut("page"), accuracy: cut("accuracy") };
    if (card.id !== id || typeof card.title !== "string" || !card.accuracy || typeof card.accuracy !== "object") return null;
    return card;
  } catch {
    return null;
  }
}
