/**
 * The action layer: the one place where Stoodfast questions are answered in this package.
 * The MCP handler (mcp.ts), the hosted Worker and the convenience functions in index.ts
 * are thin adapters over `Library.run`. Same actions, inputs, statuses and envelope as
 * the Python package (python/src/stoodfast/actions.py); both read spec/actions.json.
 */
import { accuracyBrief, accuracyOf, asWritten, EXACT_AS_WRITTEN, normaliseStatus } from "./accuracy.ts";
import { makeCitation } from "./cite.ts";
import { build, constantValue, Deadline, judge, meaningfulDigits, MIN_NORMAL, NUMBER_RE, parse, RangeGuard, readNumber, STABILITY_RUNS } from "./evaluate.ts";
import { showFloat, TIE_DIGITS } from "./rounding.ts";
import Decimal from "./vendor/decimal.mjs";
import { Budget, buildWide, context, digitsAgreeing, readWide, showWide, WIDE_DIGITS_MAX, wideCapable, wideConstant, wideToFloat } from "./wide.ts";
import type { Wide } from "./wide.ts";
import type { Parsed } from "./evaluate.ts";
import { ArbBackend, Ball, buildArb, INTEGRAL, NotProvable, Prover, Workspace } from "./arb.ts";
import { claimWords, normalizeSiteIndex, SearchIndex, stem, symbolKey } from "./search.ts";
import { recordCard, SiteShards, siteName } from "./shards.ts";
import type { SearchDoc } from "./search.ts";
import { checkId, CONSTANTS, findAction, ID_RE, invalid, NOTICE, notFound, refused, SPEC, StoodfastError, validateArgs } from "./spec.ts";
import { Store } from "./store.ts";
import type { Doc, StoreOptions } from "./store.ts";
import type { Accuracy, Citation, Dict, Envelope, Status } from "./types.ts";

const NAME_RE = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;
/** Most results returned per request when searching through the site's index files (each result costs one record fetch). */
const SHARD_PAGE_MAX = 15;
const SHARD_PAGE_MAX_WITH_STATUS = 8;
/** With a status filter beside words, a symbol or a quantity: how many of the best matches have their own record read for its status. */
const SHARD_EXAMINED_FOR_STATUS = 12;
const SHARD_STOP = new Set("and are for from its that the this with".split(" "));
const SHARD_MAX_WORDS = 8;      // words of one query that are looked up in the site's word index
const NEAR_MATCHES = 5;
const SUMMARY_FORMS = ["text", "latex", "python"];

/** A decimal text as double precision sees it: a value it can hold in full, one outside its range, or not a number at all. */
function referenceKind(text: unknown): "ok" | "out of range" | "unreadable" {
  if (typeof text === "number") return Number.isFinite(text) ? "ok" : "out of range";
  if (typeof text !== "string" || !/^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,12})?$/.test(text.trim())) return "unreadable";
  const v = Number(text);
  if (!Number.isFinite(v)) return "out of range";
  if (v === 0) return /[1-9]/.test(text.split(/[eE]/)[0]) ? "out of range" : "ok";       // a non-zero value that rounds to zero
  return Math.abs(v) < MIN_NORMAL ? "out of range" : "ok";
}

/**
 * True when the test values of a pure form belong to the exact decimals printed as their inputs (test_values_version 2:
 * each row also states how many digits are known, and how). Without it they belong to the float64 numbers nearest to
 * the inputs printed, as every file had it before.
 */
function exactPoints(part: Dict): boolean {
  return part.test_values_version === 2
    || (Array.isArray(part.test_values) && part.test_values.some((t: unknown) => !!t && typeof t === "object" && "certainty" in (t as Dict)));
}

/** The relative difference a right answer can show against a row that states `digits` digits; 0 when it states none. */
function rowTolerance(row: Dict): number {
  return Number.isInteger(row.digits) && row.digits >= 1 && row.digits <= 300 ? 10 ** -(row.digits - 1) : 0;
}

const EXACT_INPUTS = "each input is the exact decimal shown";
const ENCLOSURES_MEET = "each value's enclosure against the record's own proven enclosure: they meet";

/**
 * A record's test point. `exact`: the decimal printed, at any length. Otherwise a number of at most 17 significant digits
 * is the float64 value it was printed from, and a longer one is an exact decimal.
 */
function readTestPoint(value: unknown, be: ArbBackend, exact: boolean): Ball {
  const text = String(value).trim(), kind = referenceKind(text);
  if (kind === "unreadable") throw invalid("a test point is not a decimal number");
  const significant = text.split(/[eE]/)[0].replace(/[+\-.]/g, "").replace(/^0+/, "").length;
  return !exact && significant <= 17 && kind === "ok" ? be.fromFloat(Number(text)) : be.fromText(text);
}

const MPMATH_HINT = "use the Python package with its calculators (pip install 'stoodfast[mpmath,arb]'; stoodfast eval <id> name=value): it computes at any size and precision, with proven digits where the form allows";
const PROVEN_HINT = "the Python package gives proven digits: pip install 'stoodfast[arb]', then stoodfast eval <id> name=value --proven";
export const COMPUTED = "computed, not proven";
export const PROVEN = "proven digits";
/** A record's printed value that differs from the proven one by more than this means that one of them is wrong (as in the Python package). */
const PROVEN_CHECK_LIMIT = 1e-6;
/**
 * The decimal calculator on the hosted connector (Cloudflare's free plan: 10 ms of processor time a request).
 * It answers only where double precision refuses or loses digits; shows 15 digits at most; works at 21 and 31
 * digits; checks itself against one of the record's test points; and may spend the work of about 800
 * multiplications at 40 digits. Measured in HOSTING.md.
 */
export const HOSTED_WIDE = { wideForMoreDigits: false, wideDigitsMax: 15, wideDigitsOnRefusal: 15, wideBudget: 800, wideCheckPoints: 1, wideGuardDigits: [6, 10] as [number, number] };

/** The decimal expansion of the binary value a float64 holds, in full (0.1 is 0.1000000000000000055511151231257827...). */
export function exactDecimal(x: number): string {
  if (x === 0 || !Number.isFinite(x)) return x === 0 ? "0" : String(x);
  const view = new DataView(new ArrayBuffer(8));
  view.setFloat64(0, Math.abs(x));
  const bits = view.getBigUint64(0);
  const biased = Number((bits >> 52n) & 0x7ffn);
  let mantissa = bits & ((1n << 52n) - 1n);
  let exp2 = biased === 0 ? -1074 : biased - 1075;
  if (biased !== 0) mantissa |= 1n << 52n;
  while (mantissa % 2n === 0n && exp2 < 0) { mantissa /= 2n; exp2 += 1; }
  // mantissa * 2^exp2 = digits * 10^exp10
  let digits = exp2 >= 0 ? (mantissa << BigInt(exp2)).toString() : (mantissa * 5n ** BigInt(-exp2)).toString();
  let exp10 = exp2 >= 0 ? 0 : exp2;
  const stripped = digits.replace(/0+$/, "");
  exp10 += digits.length - stripped.length;
  digits = stripped;
  const lead = digits.length - 1 + exp10;                           // the power of ten of the first digit
  const sign = x < 0 ? "-" : "";
  if (lead > -30 && lead < 40) {
    if (exp10 >= 0) return sign + digits + "0".repeat(exp10);
    if (lead >= 0) return sign + digits.slice(0, lead + 1) + "." + digits.slice(lead + 1);
    return sign + "0." + "0".repeat(-lead - 1) + digits;
  }
  return sign + digits[0] + (digits.length > 1 ? "." + digits.slice(1) : "") + "e" + (lead < 0 ? "-" : "+") + Math.abs(lead);
}

/**
 * A decimal text's digits without leading and trailing zeros, and the power of ten of the last one: the same for two
 * texts exactly when they name the same number.
 */
function significand(text: string): string {
  const m = /^-?([0-9]*)\.?([0-9]*)(?:e([+-]?[0-9]+))?$/i.exec(text);
  if (!m) return text;
  const digits = (m[1] + m[2]).replace(/^0+/, ""), short = digits.replace(/0+$/, "");
  return short ? `${short}e${Number(m[3] ?? 0) - m[2].length + digits.length - short.length}` : "0";
}

/** The refusal for a value double precision cannot hold. No number is returned. */
function outOfRange(id: string, why: "overflow" | "undefined" | "underflow"): StoodfastError {
  const what = {
    overflow: "the value at these inputs is too large for ordinary double-precision arithmetic (beyond about 1.8e308), or a step on the way to it was",
    underflow: "the value at these inputs is too small for ordinary double-precision arithmetic (below about 2.2e-308): it would be shown as zero, which it is not",
    undefined: "the arithmetic ran outside ordinary double-precision range at these inputs and gave no number",
  }[why];
  return new StoodfastError("needs_mpmath", `${id}: ${what}; no value is returned`, MPMATH_HINT, { reason: why === "undefined" ? "not a number" : why });
}

function lostPrecision(id: string, digits: number, zero: boolean): StoodfastError {
  return new StoodfastError("needs_mpmath",
    zero ? `${id}: the result at these inputs cannot be told from zero in ordinary double-precision arithmetic (terms cancel completely); no value is returned`
      : `${id}: at these inputs ordinary double-precision arithmetic keeps about ${digits} meaningful digits of the result (terms nearly cancel, or the result hangs on the last digits of the inputs); no value is returned`,
    MPMATH_HINT, { reason: "loss of precision", meaningful_digits: digits });
}

/** What an empty search says. A fact about the library, in plain words. */
export function emptySearchNote(hadQuery: boolean, near: boolean): string {
  if (!hadQuery) return "No formula in the Stoodfast library matches these filters.";
  return "Not in the Stoodfast library: no formula matches every word of the query."
    + (near ? " near_matches lists formulas that match some of the words; they are not results and may be unrelated." : "");
}
type Out = [Dict, Citation];

export interface LibraryOptions extends StoreOptions {
  store?: Store;
  /** Time allowed for one evaluation, in milliseconds. Default 5000. */
  evalTimeLimitMs?: number;
  /** Most steps (calls of a function in the formula) allowed for one evaluation, its self-check included. Default: no limit. */
  evalMaxSteps?: number;
  /** Use the wide (decimal) calculator where double precision refuses or holds too few digits. Default true. */
  wide?: boolean;
  /** Most digits the wide (decimal) calculator shows. Default 50. */
  wideDigitsMax?: number;
  /** Work the wide calculator may spend on one evaluation, in units of about one 40-digit multiplication. Default 400000. */
  wideBudget?: number;
  /** Use the wide calculator for more than 15 digits when double precision already answered. Default true. */
  wideForMoreDigits?: boolean;
  /** Digits asked of the wide calculator when it answers in place of a refusal. Default: as many as asked for. */
  wideDigitsOnRefusal?: number;
  /** Test points of the record the wide calculator checks itself against (1 to 5). Default 3 in place of a refusal, 2 for more digits. */
  wideCheckPoints?: number;
  /** Working digits beyond those asked for, at the two precisions: [first, second - first]. Default [10, 15]. */
  wideGuardDigits?: [number, number];
  /**
   * The proving calculator (see arb.ts): proves digits in ball arithmetic where the form allows it. It needs the
   * compiled engine, a separate LGPL file that is not in this package. Default: none, and results are "computed, not proven".
   */
  prover?: Prover;
}

export class Library {
  readonly store: Store;
  readonly shards: SiteShards;
  evalTimeLimitMs: number;
  evalMaxSteps: number;
  wide: boolean;
  wideDigitsMax: number;
  wideBudget: number;
  wideForMoreDigits: boolean;
  wideDigitsOnRefusal: number;
  wideCheckPoints: number | undefined;
  wideGuardDigits: [number, number];
  prover: Prover | undefined;
  private index?: { at: string; value: SearchIndex };
  private indexJob?: Promise<SearchIndex>;

  constructor(options: LibraryOptions = {}) {
    this.store = options.store ?? new Store(options);
    this.shards = new SiteShards(this.store);
    this.evalTimeLimitMs = options.evalTimeLimitMs ?? 5000;
    this.evalMaxSteps = options.evalMaxSteps ?? Infinity;
    this.wide = options.wide ?? true;
    this.wideDigitsMax = Math.max(6, Math.min(options.wideDigitsMax ?? 50, WIDE_DIGITS_MAX));
    this.wideBudget = options.wideBudget ?? 400_000;
    this.wideForMoreDigits = options.wideForMoreDigits ?? true;
    this.wideDigitsOnRefusal = options.wideDigitsOnRefusal ?? WIDE_DIGITS_MAX;
    this.wideCheckPoints = options.wideCheckPoints;
    this.wideGuardDigits = [Math.max(4, options.wideGuardDigits?.[0] ?? 10), Math.max(6, options.wideGuardDigits?.[1] ?? 15)];
    this.prover = options.prover;
  }

  // ------------------------------------------------------------ plumbing
  private citation(doc: Doc, record?: Dict | null, fingerprint?: string | null): Citation {
    const lic = { ...SPEC.license.data };
    const own = record?.license;
    if (typeof own === "string" && own) {
      lic.spdx = own;
      lic.url = record?.license_url || lic.url;
      lic.attribution = (typeof record?.attribution === "string" && record.attribution) || lic.attribution;
    } else if (own && typeof own === "object") {
      lic.spdx = own.spdx || own.id || lic.spdx;
      lic.url = own.url || lic.url;
      lic.attribution = own.attribution || lic.attribution;
    }
    const out: Dict = { source: "Stoodfast", url: doc.url };
    if (record?.page) out.page = record.page;
    out.fingerprint = fingerprint ?? null;
    const version = record?.identifier?.record_version;
    if (typeof version === "string" && version) out.record_version = version;
    out.content_sha256 = doc.sha256;
    out.retrieved = doc.retrieved;
    out.origin = doc.origin;
    out.license = lic.spdx;
    out.license_url = lic.url;
    out.attribution = lic.attribution;
    return out as Citation;
  }

  private fingerprint(record: Dict): string | null {
    return record.pure?.exact_definition?.fingerprint ?? record.most_exact_formula?.fingerprint ?? null;
  }

  private async catalog(): Promise<{ entries: Dict; fields: Dict; doc: Doc }> {
    const [cat, doc] = await this.store.readJson<Dict>("formulas/catalog.json");
    return { entries: cat.formulas ?? {}, fields: cat.fields ?? {}, doc };
  }

  private async catalogEntry(id: string): Promise<Dict | null> {
    try {
      const { entries } = await this.catalog();
      return Object.prototype.hasOwnProperty.call(entries, id) ? entries[id] : null;
    } catch {
      return null;
    }
  }

  /** The accuracy object of a record. The catalogue is consulted only for a record that does not state its own accuracy. */
  private async accuracyFor(record: Dict): Promise<Accuracy> {
    const own = record.accuracy && typeof record.accuracy === "object" && normaliseStatus(record.accuracy.status ?? record.accuracy.kind);
    return accuracyOf(record, own ? null : await this.catalogEntry(record.id));
  }

  private async record(id: string): Promise<[Dict, Doc]> {
    checkId(id);
    const path = `formulas/${id}.json`;
    const doc = await this.store.tryRead(path);
    if (!doc) {
      let near: string[] = [];
      try {
        if (await this.shards.available()) {
          near = (await this.shards.names(siteName(id))).slice(0, 3);
        } else {
          const found = (await this.searchIndex()).search({ query: id.replace(/-/g, " "), limit: 3 });
          near = found.ids.filter((i) => (found.coverage[i] ?? 0) >= 1);
        }
      } catch { /* the hint is optional */ }
      throw notFound(`no formula with id '${id}' in Stoodfast`, near.length ? "closest ids: " + near.join(", ") : "use search_formulas to find the id");
    }
    const [record] = await this.store.readJson<Dict>(path);
    if (!record || typeof record !== "object" || record.id !== id) throw notFound(`the document at ${path} is not the record of '${id}'`);
    return [record, doc];
  }

  /** The search index: the catalogue, plus the site's alias, symbol and quantity indexes when it serves them. */
  async searchIndex(): Promise<SearchIndex> {
    const { entries, fields, doc } = await this.catalog();
    if (this.index && this.index.at === doc.sha256) return this.index.value;
    if (!this.indexJob) {
      this.indexJob = (async () => {
        const docs = new Map<string, SearchDoc>();
        for (const [id, e] of Object.entries<Dict>(entries)) {
          if (!ID_RE.test(id)) continue;
          // the catalogue's own status column first: it says "reported by a lab" where the older summary said "exact"
          const status = normaliseStatus(e.accuracy_status) ?? normaliseStatus(e.claim_status) ?? normaliseStatus(e.error?.kind) ?? "unknown";
          docs.set(id, {
            title: String(e.title ?? ""), computes: String(e.computes ?? ""), fields: Array.isArray(e.fields) ? e.fields : [],
            fieldNames: Object.fromEntries((Array.isArray(e.fields) ? e.fields : []).map((f: string) => [f, fields[f] ?? f])),
            plain: "", aliases: [], symbols: [], quantity: "", extra: "", target: "",
            status: status as Status, statusBasis: "catalogue summary",
            errorText: status === "proven" || status === "measured" || status === "exact" ? (asWritten(e.error?.text ?? null) as string | null) : null,
          });
        }
        const known = new Set(docs.keys());
        const names: [string, string][] = [["aliases", "formulas/aliases.json"], ["symbols", "formulas/symbols.json"], ["quantities", "formulas/quantities.json"]];
        const loaded = await Promise.all(names.map(([, path]) => this.store.tryJson(path)));
        names.forEach(([name], k) => {
          const value = loaded[k][0];
          if (value === null) return;
          for (const [key, ids] of Object.entries(normalizeSiteIndex(value, known))) {
            for (const id of ids) {
              const d = docs.get(id)!;
              if (name === "aliases" && !d.aliases.includes(key)) d.aliases.push(key);
              else if (name === "symbols" && !d.symbols.includes(key)) d.symbols.push(key);
              else if (name === "quantities") d.quantity += " " + key;
            }
          }
        });
        const value = new SearchIndex(docs);
        this.index = { at: doc.sha256, value };
        return value;
      })().finally(() => { this.indexJob = undefined; });
    }
    return this.indexJob;
  }

  private async claims(): Promise<{ claims: Dict[]; whole: Dict; doc: Doc }> {
    const [whole, doc] = await this.store.readJson<Dict>("published-claims.json");
    const list: unknown[] = whole.formulas ?? whole.claims ?? [];
    return { claims: list.filter((c): c is Dict => !!c && typeof c === "object" && typeof (c as Dict).id === "string"), whole, doc };
  }

  // ------------------------------------------------------------- actions
  async search_formulas(a: Dict): Promise<Out> {
    if (!(String(a.query ?? "").trim() || a.field || a.symbol || a.quantity || a.status)) throw invalid("give a query, or at least one of field, symbol, quantity, status");
    if (await this.shards.available()) return this.searchWithShards(a);
    return this.searchWithCatalog(a);
  }

  /**
   * Search through the site's small index files: a few fetches of at most 15 kB each, then the
   * records of the results shown. No large download and no index built here, so it fits a small
   * processor-time budget.
   *
   * What counts as a result is the site's own lookup rule (formulas/keywords/index.json): "for several
   * words, keep the ids that every word lists". Every word of the query of three letters or more that is
   * not a function word must list the formula (the word itself, its singular, or joined to its neighbour:
   * "black body" finds "blackbody"), or the whole query must be a name, the id or a symbol of the formula.
   * Otherwise the result is empty. Formulas that match only some of the words are never results: when
   * there is no result, those that match at least half the words are offered under near_matches.
   *
   * Scoring: each query word (three letters or more) adds
   * ln(1 + 2000/n) * (1 + 0.5 * (1 - position/n)) for a formula at `position` in the word's list
   * of n formulas (the site lists title matches first); the sum is scaled by coverage as in the
   * catalogue search; then +40 when the whole query is a name of the formula in the site's name
   * index (+10 more for the first formula under that name), +100 when it is the formula's id,
   * +20 when a one-word query is exactly one of its symbols (+40 when that symbol is its output).
   */
  private async searchWithShards(a: Dict): Promise<Out> {
    const sh = this.shards;
    const query: string = a.query ?? "";
    // Where a status filter gets each formula's status from, so that one request stays well under 50 fetches:
    //   with a field: the field's own list carries it (complete);
    //   status alone: the site's title lists, about 37 small files (complete);
    //   with words, a symbol or a quantity: the records of the best matches themselves (the 12 best are examined).
    const statusFromTitles = !!a.status && !a.field && !query && !a.symbol && !a.quantity;
    const statusFromRecords = !!a.status && !a.field && !statusFromTitles;
    const phrase = siteName(query);
    const allWords = [...new Set(phrase.split(" ").filter((t) => t.length >= 3 && !SHARD_STOP.has(t)))];
    const words = allWords.slice(0, SHARD_MAX_WORDS);
    // a long query reads more index files, so it shows fewer results: one request stays under 50 fetches
    const pageMax = (a.status && !a.field) || words.length > 6 ? SHARD_PAGE_MAX_WITH_STATUS : SHARD_PAGE_MAX;
    const limit = Math.min(a.limit ?? 10, pageMax);
    const offset: number = a.offset ?? 0;
    const scores = new Map<string, number>();
    const matched = new Map<string, Set<string>>();
    const coverage = new Map<string, number>();
    const symbolOf = new Map<string, string>();
    const add = (id: string, by: number) => scores.set(id, (scores.get(id) ?? 0) + by);

    const raw = query.trim();
    const single = raw.length > 0 && raw.split(/\s+/).length === 1;
    const symbolLike = single && (raw.length <= 3 || /[_\\{]/.test(raw));
    const quantityWords = a.quantity ? [...new Set(siteName(a.quantity).split(" ").filter((t: string) => t.length >= 3 && !SHARD_STOP.has(t)))].slice(0, 6) : [];
    // "black body" also finds "blackbody"
    const pairs = words.slice(0, -1).map((w, k) => [w, words[k + 1]] as const);
    const [lists, joined, named, byId, uses, fieldRows, quantityLists, titles, docForCitation] = await Promise.all([
      Promise.all(words.map((w) => sh.words(w).then((ids) => (ids.length ? ids : sh.words(stem(w)))))),
      Promise.all(pairs.map(([x, y]) => sh.words(x + y))),
      // the whole query as a name; failing that, its words run together ("black body" is listed as "blackbody")
      phrase ? sh.names(phrase).then((ids) => (ids.length || !phrase.includes(" ") ? ids : sh.names(phrase.replace(/ /g, "")))) : Promise.resolve([] as string[]),
      ID_RE.test(raw.toLowerCase()) && raw.includes("-") ? sh.names(raw.toLowerCase()) : Promise.resolve([] as string[]),
      a.symbol || symbolLike ? sh.symbolUses(a.symbol ?? raw) : Promise.resolve([]),
      a.field ? sh.fieldRows(a.field) : Promise.resolve(null),
      Promise.all(quantityWords.map((w: string) => sh.words(w).then((ids) => (ids.length ? ids : sh.words(stem(w)))))),
      statusFromTitles ? sh.allTitles() : Promise.resolve(null),
      this.store.read("formulas/keywords/index.json"),
    ]);

    words.forEach((w, k) => {
      const ids = lists[k];
      const weight = Math.log(1 + 2000 / Math.max(1, ids.length));
      ids.forEach((id, pos) => {
        add(id, weight * (1 + 0.5 * (1 - pos / ids.length)));
        let set = matched.get(id);
        if (!set) matched.set(id, (set = new Set()));
        set.add(w);
      });
    });
    pairs.forEach(([x, y], k) => {
      const ids = joined[k];
      const weight = Math.log(1 + 2000 / Math.max(1, ids.length));
      ids.forEach((id, pos) => {
        add(id, weight * (1 + 0.5 * (1 - pos / ids.length)));
        let set = matched.get(id);
        if (!set) matched.set(id, (set = new Set()));
        set.add(x).add(y);
      });
    });
    for (const [id, s] of scores) {
      const c = matched.get(id)!.size / words.length;
      coverage.set(id, c);
      scores.set(id, s * (0.3 + 0.7 * c) ** 2);
    }
    named.forEach((id, i) => { add(id, 40 + (i === 0 ? 10 : 0)); coverage.set(id, 1); });
    for (const id of byId) if (id === raw.toLowerCase()) { add(id, 100); coverage.set(id, 1); }
    for (const u of uses) {
      if (!symbolOf.has(u.id) || u.role === "output") symbolOf.set(u.id, u.symbol);
      if (!a.symbol) { add(u.id, u.role === "output" ? 40 : 20); coverage.set(u.id, 1); }
    }

    // Filters. With no query, a filter also supplies the candidates.
    let candidates: Set<string> | null = scores.size || query ? new Set(scores.keys()) : null;
    const restrict = (ids: Iterable<string>) => {
      const allowed = new Set(ids);
      candidates = candidates === null ? allowed : new Set([...candidates].filter((id) => allowed.has(id)));
    };
    if (a.symbol) restrict(uses.map((u) => u.id));
    if (a.field) restrict((fieldRows ?? []).map((r) => r.id));
    if (a.quantity) {
      let all: Set<string> | null = null;
      for (const ids of quantityLists) all = all === null ? new Set(ids) : new Set(ids.filter((id) => all!.has(id)));
      restrict(all ?? []);
    }
    const statusRows = titles ?? (a.status && a.field ? fieldRows : null);   // a field's own list carries each formula's status
    if (statusRows) restrict(statusRows.filter((r) => normaliseStatus(r.status) === a.status).map((r) => r.id));
    const order = [...(candidates ?? [])].sort((x, y) => ((scores.get(y) ?? 0) - (scores.get(x) ?? 0)) || (x < y ? -1 : x > y ? 1 : 0));
    // With a query, a result matches every word (coverage 1: by the word lists, or as a name, the id or a symbol).
    const strict = raw.length > 0;
    const ranked = strict ? order.filter((id) => (coverage.get(id) ?? 0) >= 1) : order;
    const partial = strict ? order.filter((id) => (coverage.get(id) ?? 0) < 1 && (coverage.get(id) ?? 0) >= 0.5) : [];
    const everMatched = new Set<string>();
    for (const set of matched.values()) for (const w of set) everMatched.add(w);

    // Details of the results shown come from the records themselves, so the status is the record's own.
    // Only the few lines a result shows are parsed (recordCard); the whole record is parsed only if that fails.
    const cards = (ids: string[]) => Promise.all(ids.map(async (id) => {
      const text = await this.store.text(`formulas/${id}.json`);
      if (text === null) return null;
      const record = recordCard(text, id) ?? (await this.store.json<Dict>(`formulas/${id}.json`));
      if (!record || record.id !== id) return null;                 // listed in an index but not served: not shown
      const own = record.accuracy && typeof record.accuracy === "object" ? normaliseStatus(record.accuracy.status ?? record.accuracy.kind) : null;
      const note = own && typeof record.accuracy.status_note === "string" && record.accuracy.status_note.trim() ? record.accuracy.status_note.trim() : null;
      const acc: Dict = own ? { status: own, value_text: typeof record.accuracy.percent_text === "string" ? asWritten(record.accuracy.percent_text) : (own === "exact" ? EXACT_AS_WRITTEN : null), status_note: note }
        : accuracyOf(record, null);
      return { record, acc };
    }));
    let page: string[];
    let loaded: Awaited<ReturnType<typeof cards>>;
    let total: number;
    if (statusFromRecords) {
      const examined = ranked.slice(0, SHARD_EXAMINED_FOR_STATUS);
      const all = await cards(examined);
      const keep = examined.map((id, k) => [id, all[k]] as const).filter(([, c]) => c && c.acc.status === a.status);
      total = keep.length;
      page = keep.slice(offset, offset + limit).map(([id]) => id);
      loaded = keep.slice(offset, offset + limit).map(([, c]) => c);
    } else {
      page = ranked.slice(offset, offset + limit);
      loaded = await cards(page);
      total = ranked.length - loaded.filter((c) => c === null).length;
    }
    const round = (x: number, places: number) => Math.round(x * 10 ** places) / 10 ** places;
    const results: Dict[] = [];
    page.forEach((id, k) => {
      const card = loaded[k];
      if (!card) return;
      const { record, acc } = card;
      const hit: Dict = {
        id, title: record.title, computes: record.computes, fields: record.fields ?? [],
        accuracy: { status: acc.status, text: acc.value_text, basis: "record" },
        score: round(scores.get(id) ?? 0, 4), coverage: round(coverage.get(id) ?? (words.length ? 0 : 1), 3),
        json: `${this.store.citeBaseUrl}/formulas/${id}.json`, page: record.page ?? `${this.store.citeBaseUrl}/formulas/${id}.html`,
      };
      if (symbolOf.has(id)) hit.matched_symbol = symbolOf.get(id);
      if (acc.status === "exact") hit.accuracy.status_label = EXACT_AS_WRITTEN;     // the code stays "exact"; this is what to show
      if (acc.status_note) {                                        // the site's sentence goes wherever the status goes
        hit.accuracy.note = acc.status_note;
        if (hit.accuracy.text === null || hit.accuracy.text === undefined || hit.accuracy.text === EXACT_AS_WRITTEN) hit.accuracy.text = acc.status_note;
      }
      results.push(hit);
    });
    const filters: Dict = {};
    for (const k of ["field", "symbol", "quantity", "status"]) if (a[k]) filters[k] = a[k];
    const data: Dict = { query, filters, total, offset, count: results.length, results, index: "site index files" };
    data.more = total > offset + results.length;
    if (data.more) data.next_offset = offset + results.length;
    if (strict && !results.length && offset === 0) {
      const unmatched = words.filter((w) => !everMatched.has(w));
      if (unmatched.length) data.unmatched_words = unmatched;
      const nearIds = partial.slice(0, NEAR_MATCHES);
      const near = (await cards(nearIds)).map((card, k) => {
        if (!card) return null;
        const id = nearIds[k], have = matched.get(id) ?? new Set<string>();
        return { id, title: card.record.title, computes: card.record.computes, coverage: round(coverage.get(id) ?? 0, 3),
          matched_words: words.filter((w) => have.has(w)), missing_words: words.filter((w) => !have.has(w)),
          json: `${this.store.citeBaseUrl}/formulas/${id}.json` };
      }).filter((x) => x !== null);
      if (near.length) data.near_matches = near;
    }
    if (allWords.length > words.length) data.words_not_checked = allWords.slice(words.length);
    if (statusFromRecords) {
      data.status_note = `the status filter was applied to the ${Math.min(ranked.length, SHARD_EXAMINED_FOR_STATUS)} best matches of ${ranked.length}; ` +
        "for every formula with a status, search by status alone, or by status and field";
    }
    if (a.field && fieldRows === null) data.note = `Stoodfast has no field '${String(a.field).slice(0, 60)}'.`;
    else if (!results.length) data.note = emptySearchNote(strict, !!data.near_matches);
    if (data.words_not_checked) data.words_note = `only the first ${SHARD_MAX_WORDS} words of a query are checked; the others were not`;
    if ((a.limit ?? 10) > pageMax) data.limit_note = `at most ${pageMax} results are returned per request here; use offset for more`;
    return [data, this.citation(docForCitation)];
  }

  private async searchWithCatalog(a: Dict): Promise<Out> {
    const index = await this.searchIndex();
    const { entries, doc } = await this.catalog();
    const query: string = a.query ?? "";
    const manyWords = new Set(siteName(query).split(" ").filter((t) => t.length >= 3 && !SHARD_STOP.has(t))).size > 6;
    const pageMax = (a.status && !a.field) || manyWords ? SHARD_PAGE_MAX_WITH_STATUS : SHARD_PAGE_MAX;      // the same page sizes everywhere
    const found = index.search({ query, field: a.field, symbol: a.symbol, quantity: a.quantity, status: a.status, limit: Math.min(a.limit ?? 10, pageMax), offset: a.offset });
    const results = found.ids.map((id) => {
      const e = entries[id], d = index.docs.get(id)!;
      const hit: Dict = {
        id, title: e.title, computes: e.computes, fields: e.fields,
        accuracy: { status: d.status, text: d.errorText, basis: d.statusBasis, ...(d.status === "exact" ? { status_label: EXACT_AS_WRITTEN } : {}) },
        score: found.scores[id] ?? 0, coverage: found.coverage[id] ?? 0,
        json: e.json || `${this.store.citeBaseUrl}/formulas/${id}.json`,
        page: `${this.store.citeBaseUrl}/formulas/${id}.html`,
      };
      if (a.symbol || (query && query.trim().split(/\s+/).length === 1)) {
        const want = symbolKey(a.symbol || query);
        const sym = d.symbols.find((s) => symbolKey(s) === want);
        if (sym) hit.matched_symbol = sym;
      }
      return hit;
    });
    const filters: Dict = {};
    for (const k of ["field", "symbol", "quantity", "status"]) if (a[k]) filters[k] = a[k];
    const data: Dict = { query, filters, total: found.total, offset: a.offset ?? 0, count: results.length, results, library_size: Object.keys(entries).length };
    data.more = found.total > (a.offset ?? 0) + results.length;
    if (data.more) data.next_offset = (a.offset ?? 0) + results.length;
    if ((a.limit ?? 10) > pageMax) data.limit_note = `at most ${pageMax} results are returned per request here; use offset for more`;
    if (!results.length) {
      if (found.unmatched.length) data.unmatched_words = found.unmatched;
      const near = found.near.filter((n) => entries[n.id]).map((n) => ({ id: n.id, title: entries[n.id].title, computes: entries[n.id].computes,
        coverage: n.coverage, matched_words: n.matched, missing_words: n.missing,
        json: entries[n.id].json || `${this.store.citeBaseUrl}/formulas/${n.id}.json` }));
      if (near.length && (a.offset ?? 0) === 0) data.near_matches = near;
      data.note = emptySearchNote(!!query.trim(), !!data.near_matches);
    }
    return [data, this.citation(doc)];
  }

  async get_formula(a: Dict): Promise<Out> {
    const [record, doc] = await this.record(a.id);
    const acc = await this.accuracyFor(record);
    const cit = this.citation(doc, record, this.fingerprint(record));
    if (a.detail === "full") return [{ record, accuracy: acc }, cit];
    const wanted: string[] = (a.forms ?? SUMMARY_FORMS).filter((f: string) => ["text", "latex", "mathml", "python"].includes(f));
    const pure: Dict = record.pure ?? {};
    const purePart = (part: string): Dict | null => {
      const p = pure[part];
      if (!p || typeof p !== "object") return null;
      const forms: Dict = {};
      for (const f of wanted) if (p[f]) forms[f] = p[f];
      const tests: unknown[] = p.test_values ?? [];
      return { fingerprint: p.fingerprint ?? null, forms, symbols: p.symbols ?? null, constants: p.constants ?? null,
        functions: p.functions ?? null, test_values: { count: tests.length, sample: tests.slice(0, 3), ...(exactPoints(p) ? { inputs_are: EXACT_INPUTS } : {}) },
        ...(wanted.includes("python") && Number.isInteger(p.python_digits) ? { python_digits: p.python_digits,
          ...(p.python_digits < 30 ? { python_note: `This code gives ${p.python_digits} digits here; the test values give more.` } : {}) } : {}) };
    };
    const exact: Dict = record.exact_definition ?? {};
    const mef = record.most_exact_formula;
    const lean: Dict | null = record.lean ?? null;
    let most: Dict | null = null;
    if (mef && typeof mef === "object") {
      most = {};
      for (const k of ["id", "name", "expression", "tuned_numbers", "label", "largest_error", "largest_error_text", "error_status", "record", "judged"]) {
        if (mef[k] !== null && mef[k] !== undefined && mef[k] !== "") most[k] = mef[k];
      }
      most.pure = purePart("most_exact_formula");
    }
    const data: Dict = {
      id: record.id, title: record.title, computes: record.computes, plain: record.plain || null, fields: record.fields,
      target: record.target ?? null,
      exact_definition: { text: exact.text ?? null, closed_form_exists: exact.closed_form_exists ?? null, code: exact.code ?? null, pure: purePart("exact_definition") },
      most_exact_formula: most,
      formula_in_use: record.formula_in_use ?? null,
      times_more_accurate: record.times_more_accurate ?? null,
      accuracy: acc,
      defined_for: record.defined_for || null, newness: record.newness || null,
      published_values: (record.published_values ?? []).slice(0, 3),
      lean: lean && Object.keys(lean).length ? { kind: lean.best_kind ?? null, repository: lean.repository ?? null, commit: lean.commit ?? null,
        proved: (lean.links ?? []).slice(0, 3).map((l: Dict) => l.proved ?? null) } : null,
      checked: record.checked ?? null,
      provenance: record.provenance ?? null,
      related_count: (record.links ?? []).length,
      urls: { page: record.page ?? null, json: record.json ?? null, pure: pure.file ?? null },
      evaluable: !!(pure.exact_definition && typeof pure.exact_definition.python === "object" && pure.exact_definition.python),
    };
    for (const k of Object.keys(data)) if (data[k] === null || data[k] === undefined) delete data[k];
    return [data, cit];
  }

  async get_accuracy(a: Dict): Promise<Out> {
    const [record, doc] = await this.record(a.id);
    const acc = await this.accuracyFor(record);
    const linked = await this.claimsForFormula(record);             // explicit links from the site only
    const short = (c: Dict) => Object.fromEntries(["id", "name", "kind", "relation", "stored_at", "formula", "range", "proven_worst_error", "claim_quoted", "verdict", "json"]
      .filter((k) => c[k] !== null && c[k] !== undefined).map((k) => [k, c[k]]));
    if (linked.length) acc.audited_claims = linked.map(short);
    const own = this.auditsOfThisFormula(record);                   // audits of this very formula, kept apart from the others
    if (own.length) acc.audits_of_this_formula = own.map(short);
    const applies = acc.applies_to as Dict | undefined;
    return [acc, this.citation(doc, record, applies?.fingerprint || this.fingerprint(record))];
  }

  async cite_formula(a: Dict): Promise<Out> {
    const [record, doc] = await this.record(a.id);
    const acc = await this.accuracyFor(record);
    const cit = this.citation(doc, record, this.fingerprint(record));
    const full = makeCitation(record, cit, acc.status !== "unknown" ? acc.quote : "");
    const data: Dict = { id: a.id, title: record.title };
    for (const k of a.style === "all" ? ["bibtex", "plain", "csl"] : [a.style]) data[k] = full[k];
    for (const k of ["attribution", "license", "license_url", "primary_sources"]) {
      const v = full[k];
      if (v && !(Array.isArray(v) && !v.length)) data[k] = v;
    }
    if (full.site_citation) data.site_citation = full.site_citation;
    data.how_to_cite = "Cite the Stoodfast record for the exact form, the test values and the accuracy figure; cite the primary sources for the original result.";
    return [data, cit];
  }

  async related_formulas(a: Dict): Promise<Out> {
    const [record, doc] = await this.record(a.id);
    let links: Dict[] | null = Array.isArray(record.links) ? record.links : null;
    let sourceDoc = doc;
    if (!links) {
      const [graph, gdoc] = await this.store.readJson<Dict>("formulas/graph.json");
      sourceDoc = gdoc;
      const nodes = new Map<string, Dict>((graph.nodes ?? []).map((n: Dict) => [n.id, n]));
      links = [];
      for (const l of graph.links ?? []) {
        if (l.from !== a.id && l.to !== a.id) continue;
        const other = l.from === a.id ? l.to : l.from;
        const node = nodes.get(other) ?? {};
        links.push({ type: l.type, direction: l.from === a.id ? "out" : "in", to: other, to_title: node.title, kind: node.kind, note: l.note ?? "" });
      }
    }
    const want: string | null = a.type ? String(a.type).trim().toLowerCase() : null;
    const types: Record<string, number> = {};
    const out: Dict[] = [];
    for (const l of links) {
      if (!l || typeof l !== "object") continue;
      const t = String(l.type ?? "");
      types[t] = (types[t] ?? 0) + 1;
      if (want && t.toLowerCase() !== want) continue;
      const item: Dict = { id: l.to, title: l.to_title, type: t, direction: l.direction, kind: l.kind, note: l.note || null };
      if (l.kind === "formula" && typeof l.to === "string" && ID_RE.test(l.to)) item.json = `${this.store.citeBaseUrl}/formulas/${l.to}.json`;
      for (const k of Object.keys(item)) if (item[k] === null || item[k] === undefined) delete item[k];
      out.push(item);
    }
    const data = {
      id: a.id, title: record.title, total: out.length, types,
      reading: "direction 'out' reads: this formula <type> the other; 'in' reads: the other <type> this formula",
      related: out.slice(0, a.limit ?? 25),
    };
    return [data, this.citation(sourceDoc, record, this.fingerprint(record))];
  }

  // ---- audited claims ---------------------------------------------------
  // Links between an audit and a library formula are taken only from what the site states: the
  // formula record's audited_everyday_formulas, and library_formula in the claims index and in
  // claims/<id>.json. Nothing is inferred from names.
  //
  // The claims index comes in two shapes, both read here: one file with a "claims" map, or (when
  // that would pass the site's 15 kB limit) a file that lists "parts", each part holding a slice of
  // the map in sorted id order. An older site has only published-claims.json.
  /** ids: read only the parts that can hold these ids (null: every part). */
  private async claimsIndex(ids: string[] | null = null): Promise<{ index: Record<string, Dict>; about: Dict; doc: Doc }> {
    const { containers, main } = await this.shards.splitFile("claims/index.json", "claims", ids);
    if (main && (containers.length || Array.isArray(main.parts) || (main.claims && typeof main.claims === "object"))) {
      const index: Record<string, Dict> = {};
      for (const c of containers) {
        for (const [k, v] of Object.entries<Dict>(c)) if (ID_RE.test(k) && v && typeof v === "object") index[k] = v;
      }
      const about: Dict = { about: main.about ?? null, label_rule_note: main.label_rule_note ?? null,
        label_rule: main.label_rule ? `${this.store.citeBaseUrl}/claims/index.json` : null, count: main.count ?? null };
      return { index, about, doc: await this.store.read("claims/index.json") };
    }
    const { claims, whole, doc } = await this.claims();             // the oldest layout: one large file
    const index: Record<string, Dict> = {};
    for (const c of claims) {
      const name = c.title ?? c.formula ?? null;
      const absolute = c.error_kind === "absolute";                 // then the site's own text, never a percent
      index[c.id] = { name, kind: c.kind ?? "proven error bound", label: c.category ?? null, error_kind: c.error_kind ?? null,
        library_formula: this.libraryFormula(c),
        results: [{ name, range: c.range_text ?? c.proven_range ?? null,
          proven_worst_error: (absolute ? c.proven_upper_bound_text : c.proven_upper_bound_pct) ?? null, verdict: c.verdict ?? null }] };
    }
    return { index, about: { about: whole._about ?? whole.about ?? null, method: whole.method ?? null }, doc };
  }

  /** The library formula a claim file or index entry names, or null. */
  private libraryFormula(claim: Dict): string | null {
    let v: unknown = claim.library_formula;
    if (v && typeof v === "object") v = (v as Dict).id;
    if (typeof v !== "string") v = ["formula_id", "library_id", "parent_formula"].map((k) => claim[k]).find((x) => typeof x === "string");
    return typeof v === "string" && ID_RE.test(v) ? v : null;
  }

  /** The claim's own file, or its entry in published-claims.json on a site that has no claim files. */
  private async oneClaim(id: string): Promise<[Dict, Doc] | [null, null]> {
    const [own, doc] = await this.store.tryJson<Dict>(`claims/${id}.json`);
    if (own && doc && own.id === id) return [own, doc];
    if ((await this.store.text("claims/index.json")) !== null) return [null, null];       // a site with claim files: the big file is not consulted
    try {
      const { claims, doc: mono } = await this.claims();
      const c = claims.find((x) => x.id === id);
      return c ? [c, mono] : [null, null];
    } catch {
      return [null, null];
    }
  }

  private claimSummary(c: Dict, full = false): Dict {
    if (full) return { ...c };
    const drop = new Set(["runs", "lemmas", "lemma_details", "lemma_bounds", "box_bound", "entry", "wall_seconds", "full_file"]);
    return Object.fromEntries(Object.entries(c).filter(([k]) => !drop.has(k)));
  }

  /**
   * What to read off one audit, every value exactly as the site gives it. An absolute error is
   * never turned into a percent: the site's own text for the figure is passed on.
   */
  private claimReading(c: Dict): Dict {
    const acc: Dict = c.accuracy && typeof c.accuracy === "object" ? c.accuracy : {};
    const kind = c.error_kind ?? acc.error_kind ?? null;
    // absolute: the site's own text, and the percent fields are not read; relative: its percent text
    // (the one-file layout has no accuracy object)
    const text: unknown = kind === "absolute" ? (acc.text || c.proven_upper_bound_text) : (acc.percent_text || c.proven_upper_bound_pct);
    const first: Dict = Array.isArray(c.results) && c.results[0] && typeof c.results[0] === "object" ? c.results[0] : {};
    const value = acc.value ?? c.proven_upper_bound ?? null;
    const out: Dict = {
      id: c.id, name: c.name ?? c.title ?? c.formula, kind: c.kind, label: c.label ?? c.category,
      label_rule: typeof c.label_rule === "string" ? c.label_rule : null, error_kind: kind,
      proven_worst_error_text: text, proven_worst_error: value,
      unit: acc.value !== null && acc.value !== undefined ? acc.unit : null,
      range: acc.range || c.range_text || c.proven_range, certified_value: first.certified_value,
      verdict: c.verdict, source_check: c.source_check, citation: c.citation, page: c.page,
    };
    for (const k of Object.keys(out)) if (out[k] === null || out[k] === undefined) delete out[k];
    return out;
  }

  /**
   * Audits the site links to this formula. Explicit links only. A record that lists its audits is
   * taken at its word. A record in the site's current layout (it carries an `accuracy` object) that
   * lists none has none. Only for an older record is the claims index searched for audits that name
   * the formula.
   */
  private async claimsForFormula(record: Dict): Promise<Dict[]> {
    const out: Dict[] = [];
    const seen = new Set<string>();
    const stated = record.audited_everyday_formulas;
    for (const a of Array.isArray(stated) ? stated : []) {
      const cid = a && typeof a === "object" ? (a.claim_id ?? a.id) : null;
      if (typeof cid !== "string" || !ID_RE.test(cid) || seen.has(cid)) continue;
      seen.add(cid);
      const rest = Object.fromEntries(Object.entries(a).filter(([k]) => k !== "claim_id" && k !== "id"));
      out.push({ id: cid, match: "linked", ...rest });
    }
    if (Array.isArray(stated) || (record.accuracy && typeof record.accuracy === "object")) return out;
    let index: Record<string, Dict> = {};
    try { index = (await this.claimsIndex()).index; } catch { /* no index: no links */ }
    for (const cid of Object.keys(index).sort()) {
      const entry = index[cid];
      if (seen.has(cid) || entry.library_formula !== record.id) continue;
      out.push({ id: cid, match: "linked", name: entry.name ?? null, kind: entry.kind ?? null, results: entry.results ?? null,
        json: `${this.store.citeBaseUrl}/claims/${cid}.json` });
    }
    return out;
  }

  /** Audits of this very formula (against another entry's exact definition), as the record states them. */
  private auditsOfThisFormula(record: Dict): Dict[] {
    const out: Dict[] = [];
    const seen = new Set<string>();
    for (const a of Array.isArray(record.audits_of_this_formula) ? record.audits_of_this_formula : []) {
      const cid = a && typeof a === "object" ? (a.claim_id ?? a.id) : null;
      const key = `${cid}|${a?.stored_at ?? ""}`;                  // one audit may hold several stored results for this formula
      if (typeof cid !== "string" || !ID_RE.test(cid) || seen.has(key)) continue;
      seen.add(key);
      out.push({ id: cid, match: "this formula", ...Object.fromEntries(Object.entries(a).filter(([k]) => k !== "claim_id" && k !== "id")) });
    }
    return out;
  }

  private claimRow(cid: string, e: Dict): Dict {
    const row: Dict = { id: cid, name: e.name, kind: e.kind, label: e.label, error_kind: e.error_kind, library_formula: e.library_formula,
      results: e.results, json: `${this.store.citeBaseUrl}/claims/${cid}.json` };
    for (const k of Object.keys(row)) if (row[k] === null || row[k] === undefined) delete row[k];
    return row;
  }

  /**
   * Audit ids for a query, by the words of their names (the site's claims/words.json); null when the site has no
   * such file. Every word of three characters or more that is not a generic word ("formula", "equation", ...) must
   * be carried by the audit's name.
   */
  private async claimSearch(query: string): Promise<{ hits: Map<string, string[]>; required: string[]; ignored: string[]; unmatched: string[] } | null> {
    const generic = new Set<string>(SPEC.claims.generic_words.words);
    const every = [...new Set(claimWords(query))];
    const required = every.filter((w) => w.length >= 3 && !generic.has(w));
    const { containers, main } = await this.shards.splitFile("claims/words.json", "words", required);
    if (!main) return null;
    const table: Dict = Object.assign(Object.create(null), ...containers);
    const hits = new Map<string, string[]>();
    for (const w of required) {
      for (const cid of Array.isArray(table[w]) ? table[w] : []) {
        if (typeof cid !== "string" || !ID_RE.test(cid)) continue;
        const list = hits.get(cid);
        if (list) list.push(w); else hits.set(cid, [w]);
      }
    }
    return { hits, required, ignored: every.filter((w) => !required.includes(w)), unmatched: required.filter((w) => !Array.isArray(table[w])) };
  }

  async get_claims(a: Dict): Promise<Out> {
    const full = a.detail === "full";
    const reading: Dict = SPEC.claims;
    const clean = (data: Dict): Dict => {
      for (const k of Object.keys(data)) if (data[k] === null || data[k] === undefined) delete data[k];
      return data;
    };
    if (a.id) {
      checkId(a.id);
      const [claim, doc] = await this.oneClaim(a.id);
      if (claim && doc) {
        const linked = this.libraryFormula(claim);
        const data: Dict = { kind: "claim", summary: this.claimReading(claim), claim: this.claimSummary(claim, full),
          error_kinds: reading.error_kinds, reading: reading.reading };
        if (linked) data.library_formula = { id: linked, match: "linked", json: `${this.store.citeBaseUrl}/formulas/${linked}.json` };
        const same = claim.audited_formula_record;
        if (same && typeof same === "object" && typeof same.id === "string" && ID_RE.test(same.id)) {
          // the audited formula is itself a library entry: not the entry it was audited against
          data.audited_formula_record = clean({ id: same.id, title: same.title, match: "the audited formula itself", json: `${this.store.citeBaseUrl}/formulas/${same.id}.json` });
        }
        const variant = claim.variant_formula_record;
        if (variant && typeof variant === "object" && typeof variant.id === "string" && ID_RE.test(variant.id)) {
          // a library entry that is a variant of the audited formula, with its own stored result in this audit
          data.variant_formula_record = clean({ id: variant.id, title: variant.title, stored_as: variant.stored_as, what: variant.what,
            match: "a variant of the audited formula", json: `${this.store.citeBaseUrl}/formulas/${variant.id}.json` });
        }
        return [data, this.citation(doc, claim)];
      }
      const [record, rdoc] = await this.record(a.id).catch((e) => {        // neither an audit nor a formula
        if (e instanceof StoodfastError && e.code === "not_found") {
          throw notFound(`no audit or formula with id '${a.id}' in Stoodfast`, "get_claims with a query finds audits; search_formulas finds formulas");
        }
        throw e;
      });
      const linked = await this.claimsForFormula(record);
      const own = this.auditsOfThisFormula(record);
      const wanted = [...linked, ...own].map((c) => c.id);
      const listing = wanted.length ? await this.claimsIndex(wanted) : null;
      const withLabel = async (c: Dict) => {
        const entry: Dict = listing?.index[c.id] ?? {};
        let row: Dict = { ...c };
        // the site's label, from its index, beside the record's own fields; the label is of the audit's headline
        // formula, so a row for another stored result of the audit (stored_at) does not take it
        for (const k of c.stored_at ? ["error_kind"] : ["label", "error_kind"]) {
          if (entry[k] !== null && entry[k] !== undefined && !(k in row)) row[k] = entry[k];
        }
        if (full) row = { ...((await this.oneClaim(c.id))[0] ?? {}), ...row };
        return row;
      };
      const rows = await Promise.all(linked.map(withLabel)), ownRows = await Promise.all(own.map(withLabel));
      // Two different things, kept apart: audits of this very formula (how far it is from the exact definition of
      // another entry), and audits of other published formulas for the same quantity.
      const data = clean({ kind: "claims_for_formula", formula: { id: a.id, title: record.title }, count: rows.length, claims: rows,
        label_rule: listing?.about.label_rule, label_rule_note: listing?.about.label_rule_note, error_kinds: reading.error_kinds,
        audits_of_this_formula: ownRows.length ? ownRows : null,
        reading_of_lists: ownRows.length ? "audits_of_this_formula: audits of this formula itself, against the exact definition of another entry. claims: audits of other published formulas for the same quantity, against this entry's exact definition." : null,
        note: rows.length ? null : ownRows.length ? "No other published formula for this quantity is audited against this entry; audits_of_this_formula lists the audits of this formula itself."
          : "The site links no audited claim to this formula." });
      const fromRecord = (Array.isArray(record.audited_everyday_formulas) && record.audited_everyday_formulas.length > 0) || own.length > 0;
      return [data, fromRecord || !listing ? this.citation(rdoc, record) : this.citation(listing.doc)];
    }
    if (a.query) {
      const found = await this.claimSearch(a.query);
      if (found) {
        // The same strict rule as the formula search: an audit is a result only when its name carries every word.
        // A word that matches no audit means there is no such audit; partial matches are near matches.
        const { hits, required, ignored, unmatched } = found;
        const { index, about, doc } = await this.claimsIndex([...hits.keys()]);
        const order = [...hits.keys()].filter((c) => c in index)
          .sort((x, y) => (hits.get(y)!.length - hits.get(x)!.length) || (x < y ? -1 : x > y ? 1 : 0));
        const full = order.filter((c) => required.length > 0 && hits.get(c)!.length === required.length);
        const rows = full.map((c) => ({ ...this.claimRow(c, index[c]), matched_words: hits.get(c)!, coverage: 1 }));
        const data: Dict = { kind: "claim_list", query: a.query, count: rows.length, claims: rows, words_used: required, words_ignored: ignored,
          index: "site word index", label_rule: about.label_rule, label_rule_note: about.label_rule_note, about: about.about, error_kinds: reading.error_kinds };
        if (!rows.length) {
          if (unmatched.length) data.unmatched_words = unmatched;
          const near = order.filter((c) => hits.get(c)!.length * 2 >= required.length).slice(0, NEAR_MATCHES).map((c) => clean({
            id: c, name: index[c].name, label: index[c].label, coverage: Math.round(hits.get(c)!.length / required.length * 1000) / 1000,
            matched_words: hits.get(c)!, missing_words: required.filter((w) => !hits.get(c)!.includes(w)), json: `${this.store.citeBaseUrl}/claims/${c}.json` }));
          if (near.length) data.near_matches = near;
          data.note = "No audit in the Stoodfast library carries every word of the query."
            + (near.length ? " near_matches lists audits that carry some of the words; they are not results and may be of other formulas." : "");
        }
        return [clean(data), this.citation(doc)];
      }
    }
    const { index, about, doc } = await this.claimsIndex();
    let rows: Dict[] = Object.keys(index).sort().map((cid) => this.claimRow(cid, index[cid]));
    if (a.query) {                                                  // an older site with no word index: rank the names here
      const docs = new Map<string, SearchDoc>(rows.map((r) => [r.id, {
        title: String(r.name ?? ""), computes: "", fields: [], fieldNames: {}, plain: "", aliases: [], symbols: [], quantity: "",
        extra: String(r.library_formula ?? "").replace(/-/g, " "), target: "", status: "unknown" as Status, statusBasis: "", errorText: null,
      }]));
      const order = new SearchIndex(docs).search({ query: a.query, limit: 200 }).ids;
      rows = order.map((id) => rows.find((r) => r.id === id)!);
    }
    return [clean({ kind: "claim_list", query: a.query ?? null, count: rows.length, claims: rows, label_rule: about.label_rule,
      label_rule_note: about.label_rule_note, about: about.about, method: about.method, error_kinds: reading.error_kinds }), this.citation(doc)];
  }

  // ---- evaluation -------------------------------------------------------
  async evaluate_formula(a: Dict): Promise<Out> {
    const limits = SPEC.limits;
    const id: string = a.id;
    const inputs: Dict = a.inputs;
    const digits: number = a.digits ?? 30;
    const form: string = a.form ?? "auto";
    if (a.proven === true && !this.prover) {
      throw new StoodfastError("refused", "proven digits need ball arithmetic (Arb), which this implementation does not have; no value is returned",
        PROVEN_HINT, { reason: "no ball arithmetic here" });
    }
    const [record, doc] = await this.record(id);
    if (!inputs || typeof inputs !== "object" || Array.isArray(inputs)) throw invalid("inputs must be an object of symbol name to value");
    if (Object.keys(inputs).length > limits.inputs_max) throw invalid(`too many inputs (limit ${limits.inputs_max})`);
    for (const name of Object.keys(inputs)) {
      if (!NAME_RE.test(name)) throw invalid(`input name ${JSON.stringify(name.slice(0, 40))} is not a symbol name`);
    }
    const pure: Dict = record.pure ?? {};
    const candidates: Record<string, Dict> = {};
    for (const [key, part] of [["exact", "exact_definition"], ["most_exact", "most_exact_formula"]]) {
      const p = pure[part];
      if (p && typeof p === "object" && p.python && typeof p.python === "object" && typeof p.python.target === "string") candidates[key] = p;
    }
    if (!Object.keys(candidates).length) {
      throw refused(`${id} has no evaluable pure form on record`, "get_formula shows the definition as text; some records have no closed expression");
    }
    if (form !== "auto" && !(form in candidates)) {
      throw refused(`${id} has no ${form.replace(/_/g, " ")} pure form on record`, "forms on record: " + Object.keys(candidates).join(", "));
    }

    // Parse (and whitelist-check) every form on record before anything is computed.
    interface Plan { part: Dict; target: Parsed; consts: string[]; inputFns: Record<string, Parsed>; symbols: Dict; params: string[] }
    const plans: Record<string, Plan> = {};
    for (const [key, p] of Object.entries(candidates)) {
      const target = parse(p.python.target);
      const listed: string[] = (Array.isArray(p.constants) ? p.constants : []).filter((c: unknown) => typeof c === "string");
      const symbols: Dict = p.symbols && typeof p.symbols === "object" && !Array.isArray(p.symbols) ? p.symbols : {};
      const inputFns: Record<string, Parsed> = {};
      for (const [k, src] of Object.entries(p.python)) {
        if (k.startsWith("input:") && typeof src === "string" && NAME_RE.test(k.slice(6))) inputFns[k.slice(6)] = parse(src);
      }
      const ordered = [...target.args];
      for (const fn of Object.values(inputFns)) for (const arg of fn.args) if (!ordered.includes(arg)) ordered.push(arg);
      const has = (o: Dict, k: string) => Object.prototype.hasOwnProperty.call(o, k);
      const consts = ordered.filter((x) => listed.includes(x) || (!has(symbols, x) && has(CONSTANTS, x)));
      plans[key] = { part: p, target, consts, inputFns, symbols, params: ordered.filter((x) => !consts.includes(x) && !has(inputFns, x)) };
    }

    const given = new Set(Object.keys(inputs));
    type Way = ["direct", null, null] | ["solve", string, string[]] | null;
    const how = (key: string): Way => {
      const plan = plans[key];
      const params = new Set(plan.params);
      // a symbol the record declares but this expression does not use may be given; it is ignored
      const unused = new Set(Object.keys(plan.symbols).filter((s) => !params.has(s) && !(s in plan.inputFns) && !plan.consts.includes(s)));
      const free = new Set([...given].filter((g) => !plan.consts.includes(g) && !unused.has(g)));
      const same = free.size === params.size && [...free].every((f) => params.has(f));
      if (same) return ["direct", null, null];
      const unknown = [...params].filter((p) => !free.has(p));
      const extra = [...free].filter((f) => !params.has(f));
      if (unknown.length === 1 && extra.length && extra.every((e) => Object.prototype.hasOwnProperty.call(plan.inputFns, e))) {
        const u = unknown[0];
        const available = new Set([...free, ...plan.consts, u]);
        if (extra.every((e) => plan.inputFns[e].args.every((arg) => available.has(arg)))) return ["solve", u, extra.sort()];
      }
      return null;
    };
    const order = (form === "auto" ? ["exact", "most_exact"] : [form]).filter((k) => k in plans);
    const ways: Record<string, Way> = Object.fromEntries(order.map((k) => [k, how(k)]));
    const key = order.find((k) => ways[k]?.[0] === "direct") ?? order.find((k) => ways[k]);
    if (!key) {
      const needs: Dict = {};
      for (const k of order) {
        const plan = plans[k];
        const symbols: Dict = {};
        for (const n of [...plan.params, ...Object.keys(plan.inputFns).sort()]) if (plan.symbols[n]) symbols[n] = plan.symbols[n];
        needs[k] = { inputs: plan.params, ...(Object.keys(plan.inputFns).length ? { or_instead_of_one_input: Object.keys(plan.inputFns).sort() } : {}), symbols };
      }
      throw invalid(`the inputs given (${[...given].sort().join(", ") || "none"}) do not fit ${id}`, "give exactly the inputs one form needs", { needs });
    }
    const [mode, unknown, solveFrom] = ways[key]!;
    const plan = plans[key];
    const part = plan.part;
    const exact = exactPoints(part);                                  // its test values belong to the exact decimals printed
    const deadline = new Deadline(this.evalTimeLimitMs, this.evalMaxSteps);
    type Outcome = {
      text: string; float: number | null; digits: number; backend: string; note: string; check: Dict; warnings: string[];
      users: string[]; constShown: Record<string, string>; computed: Record<string, string>; solved: Dict | null;
      inputsRead: Dict; extra: Dict; certainty?: string;
    };
    const showDouble = showFloat;

    /** What each input was read as, for the calculators that read every digit, with a warning for floats that are not short decimals. */
    const exactInputs = (users: string[], warnings: string[]): Dict => {
      const inputsRead: Dict = {};
      const floats: string[] = [];
      for (const n of Object.keys(inputs)) {
        if (!users.includes(n) && !plan.consts.includes(n)) continue;
        const raw = inputs[n];
        if (typeof raw === "number") {
          inputsRead[n] = { given: String(raw), read_as: "float64 value given", value: exactDecimal(raw) };
          if (significand(inputsRead[n].value) !== significand(String(raw))) floats.push(n);          // not a short decimal
        } else {
          inputsRead[n] = { given: String(raw), read_as: "exact decimal", value: String(raw).trim() };
        }
      }
      if (floats.length) {
        const one = floats[0], value = String(inputsRead[one].value);
        warnings.push(`${floats.join(", ")} came as ${floats.length > 1 ? "floating-point numbers" : "a floating-point number"} and ${floats.length > 1 ? "were" : "was"} read as the binary value held (${one} = ${value.slice(0, 40)}${value.length > 40 ? "..." : ""}); give a decimal string ("${inputsRead[one].given}") to have exactly that decimal`);
      }
      return inputsRead;
    };

    // ---- the proving calculator: every step in ball arithmetic, precision raised until the digits are pinned down ----
    const viaArb = (prover: Prover): Outcome => prover.session((tools) => {
      if (mode === "solve") {
        throw new NotProvable(`${unknown} has to be solved for from ${solveFrom!.join(", ")} (a root search, which has no rigorous enclosure here)`);
      }
      for (const form of [plan.target, ...Object.values(plan.inputFns)]) if (form.mpNames.has("quad")) throw new NotProvable(INTEGRAL);
      const has = (o: Dict, k: string) => Object.prototype.hasOwnProperty.call(o, k);
      const constShown: Record<string, string> = {};
      /** Everything that depends on the working precision only: the constants, and the forms ready to run. */
      const prepare = (be: ArbBackend) => {
        const table: Record<string, Ball> = {};
        const fromTable = (name: string, trail: string[] = []): Ball => {
          if (!has(table, name)) {
            if (trail.includes(name) || trail.length > 8) throw refused(`constant '${name}' is defined in terms of itself`);
            const entry = has(CONSTANTS, name) ? CONSTANTS[name] : null;
            if (!entry) throw refused(`the value of constant '${name}' is not known to this client`, "pass it as an input");
            const text = entry.value.trim();
            if (NUMBER_RE.test(text)) table[name] = be.fromText(text);
            else {
              if (text.length > 200 || !/^[A-Za-z0-9_+\-*/^(). ]+$/.test(text)) throw refused("constant definition refused");
              const names = [...new Set(text.match(/(?<![0-9.A-Za-z_])[A-Za-z_][A-Za-z0-9_]*/g) ?? [])].filter((n) => n !== "pi");
              const source = `def c(${names.join(", ")}):\n    return ${text.replace(/\^/g, "**").replace(/(?<![0-9.A-Za-z_])pi(?![A-Za-z0-9_])/g, "mp.pi")}\n`;
              table[name] = buildArb(parse(source), be)(Object.fromEntries(names.map((n) => [n, fromTable(n, [...trail, name])])));
            }
          }
          return table[name];
        };
        const consts: Record<string, Ball> = {};
        for (const c of plan.consts) {
          if (given.has(c)) {
            consts[c] = readBall(c, inputs[c], be);
            constShown[c] = String(inputs[c]);
          } else {
            consts[c] = fromTable(c);
            constShown[c] = CONSTANTS[c].value;
          }
        }
        const space = new Workspace();
        return { consts, space, target: buildArb(plan.target, be, space), inputFns: Object.entries(plan.inputFns).map(([n, fn]) => [n, buildArb(fn, be, space)] as const) };
      };
      const readBall = (name: string, value: unknown, be: ArbBackend): Ball => {
        if (typeof value === "number") {
          if (!Number.isFinite(value)) throw invalid(`input '${name}' must be finite`);
          return be.fromFloat(value);
        }
        if (typeof value !== "string") throw invalid(`input '${name}' must be a number or a decimal string`);
        const text = value.trim();
        if (text.length > limits.input_value_chars) throw invalid(`input '${name}' is too long (limit ${limits.input_value_chars} characters)`);
        if (!NUMBER_RE.test(text)) {
          throw invalid(`input '${name}' is not a decimal number: ${JSON.stringify(text.slice(0, 40))}`, "use forms like 3, 0.00012 or 1.2e-4");
        }
        return be.fromText(text);
      };
      /** The record's input functions, computed into env in whatever order their own arguments allow. */
      const fill = (ready: ReturnType<typeof prepare>, env: Record<string, Ball>): Record<string, Ball> => {
        const computed: Record<string, Ball> = {};
        ready.space.begin();
        let pending = ready.inputFns;
        for (let round = 0; pending.length && round <= ready.inputFns.length; round++) {
          pending = pending.filter(([n, run]) => {
            if (!plan.inputFns[n].args.every((arg) => arg in env)) return true;
            computed[n] = env[n] = run(env);
            return false;
          });
        }
        if (pending.length) throw refused("the record's input functions depend on each other in a way this client cannot order");
        return computed;
      };
      const prepared = new Map<number, ReturnType<typeof prepare>>();       // by working precision
      const formsAt = (be: ArbBackend) => { let r = prepared.get(be.bits); if (!r) prepared.set(be.bits, r = prepare(be)); return r; };
      const [be, got] = tools.prove((be) => {
        const ready = formsAt(be);
        const user: Record<string, Ball> = {};
        for (const [n, v] of Object.entries(inputs)) if (!plan.consts.includes(n)) user[n] = readBall(n, v, be);
        const env: Record<string, Ball> = { ...ready.consts };
        for (const [n, v] of Object.entries(user)) if (plan.params.includes(n)) env[n] = v;
        const computed = fill(ready, env);
        const replaced = Object.entries(user).filter(([n]) => n in plan.inputFns);
        for (const [n, v] of replaced) env[n] = v;                    // as given, not as recomputed
        if (replaced.length) ready.space.begin();
        return { value: ready.target(env), env, user, computed };
      }, digits);
      const value = got.value, real = be.isReal(value);

      const warnings: string[] = [];
      for (const c of plan.consts) if (given.has(c)) warnings.push(`constant ${c} overridden by the caller`);
      const ignored = Object.keys(got.user).filter((n) => !plan.params.includes(n) && !(n in plan.inputFns)).sort();
      if (ignored.length) warnings.push(`${ignored.join(", ")} given but not used: this form does not depend on ${ignored.length === 1 ? "it" : "them"}`);
      const numeric: Record<string, number> = {}, written: Record<string, string> = {};
      for (const [n, v] of Object.entries(got.env)) {
        if (plan.consts.includes(n)) continue;
        numeric[n] = be.toNumber(v);
        written[n] = be.toText(v, 8);
      }
      this.rangeWarnings(plan, numeric, record, key, warnings, written);

      // Read everything off the result now: the engine's precision changes when the test values are checked.
      const computed: Record<string, string> = {};
      for (const [n, v] of Object.entries(got.computed)) if (!(n in got.user)) computed[n] = be.toText(v, Math.min(digits, 30));
      const imagIsZero = be.imagIsZero(value);
      const out = {
        text: be.toText(value), float: real ? be.toFloat(value) : null, enclosure: be.enclosure(value),
        imaginary: imagIsZero ? null : be.enclosure(be.imagPart(value)), bits: be.bits, roots: be.rootSearches, halfWay: be.certified(value)[2] === "half way",
      };

      // The record's own test values against proven values at the same points (up to five, spread over them).
      const tests: Dict[] = (Array.isArray(part.test_values) ? part.test_values : []).filter((t: unknown) => !!t && typeof t === "object" && !!(t as Dict).at && typeof (t as Dict).at === "object");
      const n = tests.length;
      let check: Dict;
      if (!n) check = { passed: null, points: 0, of: 0, note: "no test values on record" };
      else {
        const usable = tests.map((_t, i) => i).filter((i) => ![tests[i].value, ...Object.values(tests[i].at)].some((v) => referenceKind(v) === "unreadable"));
        const unreadable = n - usable.length, m = usable.length;
        if (!m) throw refused(`${id} could not be checked against its test values (the record's test values could not be read), so no value is returned`);
        // The same five points as ever, the one nearest to the caller's inputs first: it costs about what the value did.
        const distance = (i: number) => Object.entries(tests[i].at).reduce((sum, [k, v]) => {
          const x = numeric[k], y = Number(v);
          return sum + (x === y || !(k in numeric) ? 0 : x * y > 0 ? Math.min(Math.abs(Math.log(x / y)), 1e3) : 1e3);
        }, 0);
        const picks = [...new Set([0, Math.floor(m / 4), Math.floor(m / 2), Math.floor(3 * m / 4), m - 1])].map((k) => usable[k])
          .map((i) => [distance(i), i]).sort((p, q) => p[0] - q[0] || p[1] - q[1]).map(([, i]) => i);
        const toDigits = Math.min(digits, 24) + 2;
        const from = be.bits <= 200 ? be.bits : 0;                      // at the value's own precision the form is ready to run again
        let worst = 0, done = 0, skipped = 0, cut = false;
        let enclosed = 0, gap = false;                                 // rows with a proven enclosure of their own; one that does not meet ours
        let dearest = tools.spent();                                    // what the value itself cost, then the dearest point so far
        for (const i of picks) {
          // Once a point has been checked, another is begun only while half of the allowance covers it, and may not cost
          // several times what the others did: a point far from the caller's inputs is not worth the whole allowance.
          if (done && tools.spent() + 1.5 * dearest > prover.fuel / 2) { cut = true; break; }
          const before = tools.spent();
          try {
            const check = () => tools.prove((b) => {
              const ready = formsAt(b);
              const env: Record<string, Ball> = { ...ready.consts };
              for (const [k, v] of Object.entries(tests[i].at)) env[k] = readTestPoint(v, b, exact);
              fill(ready, env);
              return { value: ready.target(env) };
            }, toDigits, from, false);
            const [there, at] = done ? tools.within(Math.max(4 * dearest, prover.fuel / 8), check) : check();
            const row = tests[i], diff = there.relDiff(at.value, there.fromText(String(row.value)));
            if (typeof row.lower === "string" && typeof row.upper === "string") {
              gap = there.apart(at.value, row.lower, row.upper);
              enclosed++;
            } else gap = !(diff <= Math.max(PROVEN_CHECK_LIMIT, rowTolerance(row)));
            worst = Math.max(worst, diff);
            done++;
          } catch (e) {
            if (e instanceof NotProvable && !e.outOfWork) { skipped++; continue; }
            if (e instanceof StoodfastError) { skipped++; continue; }
            if (e instanceof NotProvable) { cut = true; break; }
            throw e;
          }
          dearest = Math.max(dearest, tools.spent() - before);
          if (gap) break;
        }
        const shown = Number(worst.toPrecision(3));
        // Two proven enclosures of one value meet; a record's value with no enclosure is held to the limit.
        const how = enclosed && enclosed === done ? { compared: ENCLOSURES_MEET } : { tolerance: PROVEN_CHECK_LIMIT };
        if (gap) {
          throw refused(`${id}: the proven value of the form and the record's own test values disagree (largest relative difference ${shown}): either the record's test values are wrong or this evaluator reads the form differently from the record, so no value is returned`,
            "report this to Stoodfast", { self_check: { passed: false, points: done, of: n, max_relative_difference: shown, ...how } });
        }
        if (!done) throw new NotProvable("no proven value could be had at the record's test points", cut);
        check = { passed: true, points: done, of: n, max_relative_difference: shown, ...how, against: "proven values at the record's test points" };
        if (skipped || unreadable || cut) {
          const missed = picks.length - done - skipped;
          Object.assign(check, { complete: false, not_checked: skipped + missed, note: [
            skipped ? `${skipped} of the ${picks.length} chosen test points have no proven value` : "",
            missed ? `${missed} of the ${picks.length} chosen test points were left out to stay within the processor time this server allows` : "",
            unreadable ? `${unreadable} test values could not be read` : ""].filter(Boolean).join("; ") });
        } else check.complete = true;
        if (!exact && worst > 10 ** -Math.min(digits + 4, 24)) {
          check.record_values_agree_to_digits = Math.max(0, Math.floor(-Math.log10(worst)));
          warnings.push(`the record's printed test values agree with the proven values to about ${check.record_values_agree_to_digits} digits (largest relative difference ${shown}); the value here is proven and does not rest on them`);
        }
      }
      if (check.passed === null) warnings.push("this record carries no test values, so the result is not self-checked");
      if (!real) warnings.push("the result is complex");
      const inputsRead = exactInputs(Object.keys(got.user), warnings);
      const note = "every step was ball arithmetic with a rigorous error bound (Arb): the true value of this form at the inputs as read lies between enclosure.lower and enclosure.upper, and the value shown is the true value rounded to the digits shown (a half to the even digit)"
        + (out.halfWay ? `. The true value is at most one part in 10^${digits + TIE_DIGITS} from the half way point between two decimals of ${digits} digits: the even one is shown` : "")
        + (out.roots ? ". The form holds a root search: the root was located from the record's starting value by the secant method and then proven to exist and to be the only root inside its enclosure (interval Newton test)" : "");
      if (out.imaginary && real) warnings.push("the imaginary part is not exactly zero in this arithmetic: its enclosure, which contains zero, is given as imaginary_part");
      return {
        text: out.text, float: out.float, digits, backend: "arb", check, warnings, note, certainty: PROVEN,
        users: Object.keys(got.user), constShown, computed, inputsRead, solved: null,
        extra: { enclosure: out.enclosure, working_precision_bits: out.bits, engine: prover.name, ...(out.imaginary ? { imaginary_part: out.imaginary } : {}) },
      };
    });

    // ---- the double-precision calculator: every function the package has, about 15 digits, float64 range ----
    const viaDouble = (): Outcome => {
    const warnings: string[] = [];

    // Constants come from the shared table. The caller may override a constant the form itself
    // takes; a constant that another constant is built from always keeps the table's value, so a
    // symbol of the formula that shares a name with a constant (h, c, R, ...) can never leak into,
    // say, the Stefan-Boltzmann constant.
    const tableValues: Record<string, number> = {};
    const fromTable = (name: string, trail: string[] = []): number => {
      if (!(name in tableValues)) {
        if (trail.includes(name) || trail.length > 8) throw refused(`constant '${name}' is defined in terms of itself`);
        const entry = Object.prototype.hasOwnProperty.call(CONSTANTS, name) ? CONSTANTS[name] : null;
        if (!entry) throw refused(`the value of constant '${name}' is not known to this client`, "pass it as an input");
        const names = NUMBER_RE.test(entry.value.trim()) ? [] : (entry.value.match(/(?<![0-9.A-Za-z_])[A-Za-z_][A-Za-z0-9_]*/g) ?? []);
        const deps: Record<string, number> = {};
        for (const d of names) if (d !== "pi" && Object.prototype.hasOwnProperty.call(CONSTANTS, d)) deps[d] = fromTable(d, [...trail, name]);
        tableValues[name] = constantValue(entry.value, deps);
      }
      return tableValues[name];
    };
    const constValues: Record<string, number> = {};
    const constShown: Record<string, string> = {};
    for (const c of plan.consts) {
      if (given.has(c)) {
        constValues[c] = readNumber(c, inputs[c], limits.input_value_chars);
        constShown[c] = String(inputs[c]);
        warnings.push(`constant ${c} overridden by the caller`);
      } else {
        constValues[c] = fromTable(c);
        constShown[c] = CONSTANTS[c].value;
      }
    }
    const user: Record<string, number> = {};
    for (const [n, v] of Object.entries(inputs)) if (!plan.consts.includes(n)) user[n] = readNumber(n, v, limits.input_value_chars);
    const ignored = Object.keys(user).filter((n) => !plan.params.includes(n) && !(n in plan.inputFns)).sort();
    if (ignored.length) warnings.push(`${ignored.join(", ")} given but not used: this form does not depend on ${ignored.length === 1 ? "it" : "them"}`);

    const guard = new RangeGuard();
    const runTarget = build(plan.target, deadline, guard);
    const inputRuns: Record<string, (env: Record<string, number>) => number> = {};
    for (const [n, fn] of Object.entries(plan.inputFns)) inputRuns[n] = build(fn, deadline, guard);
    const fillInputs = (env: Record<string, number>): Record<string, number> => {
      const computed: Record<string, number> = {};
      const pending = new Set(Object.keys(inputRuns));
      for (let round = 0; round <= Object.keys(inputRuns).length; round++) {
        for (const n of [...pending]) {
          if (plan.inputFns[n].args.every((arg) => arg in env)) {
            computed[n] = env[n] = inputRuns[n](env);
            pending.delete(n);
          }
        }
      }
      if (pending.size) throw refused("the record's input functions depend on each other in a way this client cannot order");
      return computed;
    };

    const env: Record<string, number> = { ...constValues };
    for (const [n, v] of Object.entries(user)) if (plan.params.includes(n)) env[n] = v;
    let solved: { value: number; method: string } | null = null;
    if (mode === "solve") {
      solved = this.solveParameter(unknown!, solveFrom!, plan.symbols, fillInputs, user, env, deadline, warnings);
      env[unknown!] = solved.value;
    }
    guard.reset();
    const computed = fillInputs(env);
    for (const [n, v] of Object.entries(user)) if (n in plan.inputFns) env[n] = v;        // as given, not as recomputed
    this.rangeWarnings(plan, env, record, key, warnings);
    if (Object.values(computed).some((v) => !Number.isFinite(v))) throw outOfRange(id, "overflow");
    const value = runTarget(env);
    // A value that double precision cannot hold, or whose digits were lost on the way, is never shown as a number.
    const verdict = judge(value, guard);
    if (!verdict.ok) throw outOfRange(id, verdict.why!);
    const unsettled = guard.unsettled;                              // an integral returned before it had settled
    // How many digits mean anything: run the form three times more with every step, and every value that is not a
    // whole number, nudged in its last place. Where the runs part company, the digits beyond are not meaningful.
    const runs: (number | null)[] = [];
    for (const run of STABILITY_RUNS) {
      try {
        guard.reset(run);
        const nudged: Record<string, number> = {};
        for (const [n, v] of Object.entries(env)) nudged[n] = n in computed && !(n in user) ? v : guard.leaf(v);
        fillInputs(nudged);
        for (const [n, v] of Object.entries(user)) if (n in plan.inputFns) nudged[n] = guard.leaf(v);
        runs.push(runTarget(nudged));
      } catch (e) {
        if (e instanceof StoodfastError && e.code === "timeout") throw e;
        runs.push(null);                                           // a nudge of one rounding error breaks the form here
      }
    }
    guard.reset();
    let meaningful = meaningfulDigits(value, runs);
    if (unsettled > 0) meaningful = Math.min(meaningful, Math.max(0, Math.floor(-Math.log10(unsettled))));
    if (meaningful < 6) throw lostPrecision(id, meaningful, value === 0);

    const check = this.selfCheck(part, plan.target.args, runTarget, fillInputs, constValues, deadline, guard);
    const beyond: number = check.beyond_stated ?? 0;                 // the largest difference at a row that states enough digits to show it
    delete check.beyond_stated;
    let shownDigits = Math.min(digits, 15, meaningful);
    if (meaningful <= 12) {                                          // a digit or two fewer is said by `digits`; more than that is said in words
      warnings.push(`about ${meaningful} digits are meaningful in double precision at these inputs (the result is sensitive to the last digits of the inputs or of the steps on the way); the Python package with mpmath gives more`);
    }
    if (check.passed === null && check.reason === "out of range") {
      throw new StoodfastError("needs_mpmath",
        `${id} could not be checked here: every test value on record that was tried is outside ordinary double-precision range, so no value is returned`,
        "use the Python package with mpmath (pip install 'stoodfast[mpmath]'), which has no such range", { self_check: check });
    }
    if (check.complete === false) {
      warnings.push(`the self-check is partial: ${check.note}`);
    }
    if (check.passed === false) {
      const worst = check.max_relative_difference as number;
      const reliable = worst > 0 && worst < 1 ? Math.floor(-Math.log10(worst)) - 1 : 0;
      if (reliable < 6) {
        throw refused(`the evaluator did not reproduce the test values on record for ${id} (largest relative difference ${worst}); no value is returned`,
          "use the Python package (pip install 'stoodfast[mpmath]'), which works at any precision", { self_check: check });
      }
      shownDigits = Math.min(shownDigits, reliable);
      check.passed = true;
      check.reduced_to_digits = reliable;
      warnings.push(`the evaluator reproduces the record's test values to about ${reliable} digits only, so the value is shown to ${shownDigits} digits`);
    }
    if (check.passed === null && check.reason === "timeout") {
      const overBudget = deadline.steps > this.evalMaxSteps;
      throw new StoodfastError("timeout",
        overBudget
          ? `${id} needs more computing than this server allows for one request (the value and its check against the record's test values), so no value is returned`
          : `${id} could not be checked against its test values in the time allowed (${check.note}), so no value is returned`,
        "use the Python package (pip install 'stoodfast[mpmath]'; stoodfast eval <id> name=value), which has no such limit", { self_check: check });
    }
    if (check.passed === null && check.of) {
      throw refused(`${id} could not be checked against its test values (${check.note}), so no value is returned`, "", { self_check: check });
    }
    if (check.passed === null) warnings.push("this record carries no test values, so the result is not self-checked");
    // Never more digits than the evaluator has shown it can reach on this form's own test values (an integral, a
    // series or a root is found to a tolerance, which the stability runs cannot see).
    const reached = beyond > 0 && check.passed === true && !check.reduced_to_digits ? Math.floor(-Math.log10(beyond)) : 15;
    if (reached < shownDigits) {
      shownDigits = reached;
      warnings.push(`this evaluator reproduces the record's test values to about ${reached} digits, so the value is shown to ${reached}`);
    }
    const shownComputed: Record<string, string> = {};
    for (const [n, v] of Object.entries(computed)) if (!(n in user)) shownComputed[n] = showDouble(v, shownDigits);
    const inputsRead: Dict = {};
    for (const n of Object.keys(inputs)) {
      if (n in user || plan.consts.includes(n)) {
        inputsRead[n] = { given: String(inputs[n]), read_as: "float64 value nearest to the number given", value: exactDecimal(Number(inputs[n])) };
      }
    }
    return {
      text: showDouble(value, shownDigits), float: value, digits: shownDigits, backend: "float64", check, warnings,
      note: "computed in double precision with a measured count of meaningful digits; checked, but not a proof",
      users: Object.keys(user), constShown, computed: shownComputed, inputsRead, extra: {},
      solved: solved ? { name: unknown, value: showDouble(solved.value, shownDigits), method: solved.method } : null,
    };
    };

    // ---- the wide calculator: decimal arithmetic of any range, elementary functions, two working precisions ----
    const wideOk = this.wide && mode === "direct" && wideCapable(plan.target) && Object.values(plan.inputFns).every(wideCapable);
    const viaWide = (wanted: number, checkPoints: number): Outcome => {
      const budget = new Budget(this.wideBudget);
      const warnings: string[] = [];
      const constShown: Record<string, string> = {};
      const at = (precision: number, point?: Dict) => {
        const ctx = context(precision);
        budget.precision(precision);
        const table: Record<string, Wide> = {};
        const fromTable = (name: string, trail: string[] = []): Wide => {
          if (!(name in table)) {
            if (trail.includes(name) || trail.length > 8) throw refused(`constant '${name}' is defined in terms of itself`);
            const entry = Object.prototype.hasOwnProperty.call(CONSTANTS, name) ? CONSTANTS[name] : null;
            if (!entry) throw refused(`the value of constant '${name}' is not known to this client`, "pass it as an input");
            const names = NUMBER_RE.test(entry.value.trim()) ? [] : (entry.value.match(/(?<![0-9.A-Za-z_])[A-Za-z_][A-Za-z0-9_]*/g) ?? []);
            const deps: Record<string, Wide> = {};
            for (const d of names) if (d !== "pi" && Object.prototype.hasOwnProperty.call(CONSTANTS, d)) deps[d] = fromTable(d, [...trail, name]);
            table[name] = wideConstant(entry.value, deps, ctx, budget, parse);
          }
          return table[name];
        };
        const env: Record<string, Wide> = {};
        for (const c of plan.consts) {
          if (given.has(c)) {
            env[c] = readWide(c, inputs[c], ctx, exactDecimal, limits.input_value_chars);
            constShown[c] = String(inputs[c]);
          } else {
            env[c] = fromTable(c);
            constShown[c] = CONSTANTS[c].value;
          }
        }
        const user: Record<string, Wide> = {};
        if (point) {                                                 // a test point of the record: exact decimals, or float64 values in their shortest form
          for (const [n, v] of Object.entries(point)) {
            const text = String(v).trim(), kind = referenceKind(text);
            if (kind === "unreadable") throw invalid("test point is not a decimal number");
            const significant = text.split(/[eE]/)[0].replace(/[+\-.]/g, "").replace(/^0+/, "").length;
            user[n] = !exact && significant <= 17 && kind === "ok" ? new ctx(exactDecimal(Number(text))) : new ctx(text);
          }
        } else {
          for (const [n, v] of Object.entries(inputs)) if (!plan.consts.includes(n)) user[n] = readWide(n, v, ctx, exactDecimal, limits.input_value_chars);
        }
        for (const [n, v] of Object.entries(user)) if (plan.params.includes(n)) env[n] = v;
        const computed: Record<string, Wide> = {};
        const pending = new Set(Object.keys(plan.inputFns));
        for (let round = 0; round <= Object.keys(plan.inputFns).length; round++) {
          for (const n of [...pending]) {
            if (plan.inputFns[n].args.every((arg) => arg in env)) {
              computed[n] = env[n] = buildWide(plan.inputFns[n], ctx, budget)(env);
              pending.delete(n);
            }
          }
        }
        if (pending.size) throw refused("the record's input functions depend on each other in a way this client cannot order");
        if (!point) for (const [n, v] of Object.entries(user)) if (n in plan.inputFns) env[n] = v;        // as given, not as recomputed
        return { value: buildWide(plan.target, ctx, budget)(env), env, user, computed, ctx };
      };
      // Two working precisions; the digits on which they agree are the digits shown. One more pair if they agree on too few.
      let low = Math.min(WIDE_DIGITS_MAX, wanted + this.wideGuardDigits[0]), high = Math.min(WIDE_DIGITS_MAX + 20, low + this.wideGuardDigits[1]);
      let first = at(low);
      // The second precision and the self-check cost about three times the first run more: if that cannot fit the
      // budget, stop now and leave the caller its first answer, not after the whole budget is spent.
      if (budget.spent * 4 > budget.limit) budget.add(budget.limit);
      let second = at(high);
      let agree = digitsAgreeing(first.value, second.value, low);
      if (agree - 1 < wanted && !(first.value.isZero() && second.value.isZero())) {
        low = high;
        high = Math.min(WIDE_DIGITS_MAX + 60, high + Math.max(20, 2 * (wanted - agree) + 10));
        first = second;
        second = at(high);
        agree = digitsAgreeing(first.value, second.value, low);
      }
      const exactZero = first.value.isZero() && second.value.isZero();
      const shown = exactZero ? wanted : Math.min(wanted, agree - 1);
      if (shown < 6) {
        throw new StoodfastError("needs_mpmath",
          `${id}: at these inputs the result does not settle in decimal arithmetic of ${low} and ${high} digits (terms cancel almost completely); no value is returned`,
          MPMATH_HINT, { reason: "loss of precision", meaningful_digits: Math.max(0, shown) });
      }
      for (const [n, v] of Object.entries(second.user)) {
        if (!plan.params.includes(n) && !(n in plan.inputFns)) warnings.push(`${n} given but not used: this form does not depend on it`);
        void v;
      }
      for (const c of plan.consts) if (given.has(c)) warnings.push(`constant ${c} overridden by the caller`);
      const numeric: Record<string, number> = {}, written: Record<string, string> = {};
      for (const [n, v] of Object.entries(second.env)) { numeric[n] = v.toNumber(); written[n] = showWide(v, 8); }
      this.rangeWarnings(plan, numeric, record, key, warnings, written);

      // The record's own test values, in the same arithmetic (inputs read as what they are: see exactPoints).
      const tests: Dict[] = (Array.isArray(part.test_values) ? part.test_values : []).filter((t: unknown) => !!t && typeof t === "object" && !!(t as Dict).at && typeof (t as Dict).at === "object");
      let check: Dict;
      if (!tests.length) {
        check = { passed: null, points: 0, of: 0, note: "no test values on record" };
        warnings.push("this record carries no test values, so the result is not self-checked");
      } else {
        const m = tests.length;
        const picks = [...new Set((checkPoints >= 5 ? [0, Math.floor(m / 4), Math.floor(m / 2), Math.floor(3 * m / 4), m - 1]
          : checkPoints >= 3 ? [0, Math.floor(m / 2), m - 1] : checkPoints === 2 ? [0, m - 1] : [Math.floor(m / 2)]))].sort((x, y) => x - y);
        const tolerance = 1e-12;
        let worst = 0, done = 0, notChecked = 0, missed = false;
        for (const i of picks) {
          try {
            const got = at(Math.min(30, low), tests[i].at).value;
            const text = String(tests[i].value).trim();
            if (referenceKind(text) === "unreadable") { notChecked++; continue; }
            const want = new (context(40))(text);
            const scale = Decimal.max(got.abs(), want.abs());
            const diff = scale.isZero() ? 0 : got.minus(want).abs().div(scale).toNumber();
            worst = Math.max(worst, diff);
            if (diff > Math.max(tolerance, rowTolerance(tests[i]))) missed = true;       // a row that states 12 digits cannot fault the 13th
            done++;
          } catch (e) {
            if (e instanceof StoodfastError && e.code === "timeout") throw e;
            notChecked++;
          }
        }
        if (!done) {
          throw refused(`${id} could not be checked against its test values in decimal arithmetic, so no value is returned`, MPMATH_HINT);
        }
        if (missed) {
          throw refused(`the decimal evaluator did not reproduce the test values on record for ${id} (largest relative difference ${Number(worst.toPrecision(3))}); no value is returned`,
            MPMATH_HINT, { self_check: { passed: false, points: done, of: m, max_relative_difference: Number(worst.toPrecision(3)), tolerance } });
        }
        check = { passed: true, points: done, of: m, max_relative_difference: Number(worst.toPrecision(3)), tolerance,
          ...(notChecked ? { complete: false, not_checked: notChecked, note: `${notChecked} of the ${picks.length} chosen test points could not be evaluated` } : { complete: true }) };
      }
      const inputsRead = exactInputs(Object.keys(second.user), warnings);
      const computed: Record<string, string> = {};
      for (const [n, v] of Object.entries(second.computed)) if (!(n in second.user)) computed[n] = showWide(v, Math.min(shown, 30));
      if (shown < wanted) warnings.push(`the two working precisions (${low} and ${high} digits) agree on ${shown} digits at these inputs, so ${shown} are shown`);
      return {
        text: showWide(second.value, shown), float: wideToFloat(second.value), digits: shown, backend: "decimal", check, warnings,
        note: `computed in decimal arithmetic of any range at two working precisions (${low} and ${high} digits); the digits shown are those on which the two agree. Checked, but not a proof`,
        users: Object.keys(second.user), constShown, computed, inputsRead, solved: null,
        extra: { working_precision_digits: [low, high], work_units: Math.round(budget.spent) },
      };
    };

    // Proven digits first, where there is an engine for it and the form allows it. What cannot be proven is computed
    // below and labelled so, with the reason.
    let outcome: Outcome | null = null;
    let notProven: string | null = null;
    if (this.prover) {
      try {
        outcome = viaArb(this.prover);
      } catch (e) {
        if (!(e instanceof NotProvable)) throw e;
        notProven = e.message;
        if (a.proven === true) {
          throw refused(`${id}: no proven value at these inputs: ${notProven}; no value is returned`,
            "without proven=true the value is computed where possible and labelled 'computed, not proven'; " + PROVEN_HINT,
            { reason: "not provable", not_proven_because: notProven });
        }
      }
    }

    // Then double precision: it is cheap and has every function. Where it has to refuse (a value outside its range,
    // digits lost to cancellation) or more digits are wanted than it holds, the wide calculator answers if the form
    // is one it can evaluate. What neither can give honestly stays a refusal.
    const most = Math.min(digits, this.wideDigitsMax);
    let refusal: unknown = null;
    /** A refusal after a proof that could not be had says why there was no proof, too. */
    const refuse = (e: unknown): unknown => {
      if (notProven && e instanceof StoodfastError) e.details = { ...(e.details ?? {}), not_proven_because: notProven };
      return e;
    };
    if (!outcome) try {
      outcome = viaDouble();
    } catch (e) {
      const worth = e instanceof StoodfastError && (e.code === "needs_mpmath" || e.code === "evaluation_failed"
        || (e.code === "refused" && /did not reproduce the test values/.test(e.message))
        || (e.code === "invalid_input" && /outside the range of float64/.test(e.message)));
      if (!wideOk || !worth) throw refuse(e);
      refusal = e;
    }
    const proven = outcome?.certainty === PROVEN;
    const short = !proven && !refusal && outcome!.digits < Math.min(13, digits);    // double precision lost digits on the way (it says so at 12 or fewer)
    if (wideOk && !proven && (refusal || short || (most > outcome!.digits && this.wideForMoreDigits))) {
      try {
        outcome = viaWide(refusal || short ? Math.max(6, Math.min(most, this.wideDigitsOnRefusal)) : most, this.wideCheckPoints ?? (refusal ? 3 : 2));
      } catch (e) {
        if (refusal) throw refuse(e instanceof StoodfastError && e.code === "timeout" ? refusal : e instanceof StoodfastError && e.code !== "evaluation_failed" ? e : refusal);
      }
    }
    const done = outcome!;
    const warnings = done.warnings;
    if (digits > done.digits && done.backend === "float64") warnings.push("this evaluator works in float64: about 15 digits; the Python package gives more");

    const acc: Accuracy = await this.accuracyFor(record);
    let formAccuracy: Dict;
    if (key === "exact") {
      formAccuracy = acc.status === "reported" || acc.status === "machine-checked" ? accuracyBrief(acc)
        : { status: "exact", status_label: EXACT_AS_WRITTEN, value: null, value_text: EXACT_AS_WRITTEN, quote: "the entry's exact definition, evaluated as written to the digits shown" };
    } else {
      formAccuracy = { ...accuracyBrief(acc), note: "the error of this formula against the exact definition, not of the arithmetic" };
    }
    if (acc.status_note) {                                          // the site's sentence goes wherever the status goes
      formAccuracy.status_note = acc.status_note;
      if (acc.value_text) formAccuracy.value_text = acc.value_text;  // the site's own line, never the bare word
      if (!String(formAccuracy.quote).includes(acc.status_note as string)) formAccuracy.quote = `${formAccuracy.quote}. ${acc.status_note}`;
      if (acc.approximation_of) formAccuracy.approximation_of = acc.approximation_of;
    }
    const target: Dict = record.target ?? {};
    const data: Dict = {
      id, title: record.title,
      form: key === "exact" ? "exact_definition" : "most_exact_formula",
      form_name: key === "exact" ? null : (record.most_exact_formula?.name ?? null),
      fingerprint: part.fingerprint ?? null,
      expression: part.text && typeof part.text === "object" ? (part.text.target ?? null) : null,
      target: Object.keys(target).length ? target : null,
      value: done.text,
      value_float: done.float,
      unit: target.unit ?? null,
      certainty: done.certainty ?? COMPUTED,
      certainty_note: done.note,
      not_proven_because: notProven,
      ...done.extra,
      inputs: Object.fromEntries(done.users.map((n) => [n, String(inputs[n])])),
      inputs_read: done.inputsRead,
      solved_parameter: done.solved,
      computed_inputs: Object.keys(done.computed).length ? done.computed : null,
      inputs_tied_by: Object.keys(plan.inputFns).length
        ? `${Object.keys(plan.inputFns).sort().join(", ")} depend on ${plan.params.join(", ")} through the record's exact definition` : null,
      constants: Object.keys(done.constShown).length ? done.constShown : null,
      digits: done.digits, backend: done.backend, steps: proven ? null : deadline.steps,
      accuracy: formAccuracy,
      self_check: done.check,
      warnings,
    };
    for (const k of Object.keys(data)) if (data[k] === null || data[k] === undefined) delete data[k];
    return [data, this.citation(doc, record, part.fingerprint || this.fingerprint(record))];
  }

  private rangeWarnings(plan: { symbols: Dict; consts: string[] }, env: Record<string, number>, record: Dict, key: string, warnings: string[],
    shown: Record<string, string> = {}): void {
    const ranges: Dict = {};
    for (const [n, info] of Object.entries<Dict>(plan.symbols)) ranges[n] = info?.range ?? null;
    if (key === "most_exact") {
      for (const [n, r] of Object.entries(record.proven_error_bound?.covers ?? {})) if (ranges[n] === null || ranges[n] === undefined) ranges[n] = r;
    }
    for (const [n, r] of Object.entries(ranges)) {
      if (!(n in env) || plan.consts.includes(n) || !Array.isArray(r) || r.length !== 2) continue;
      const v = env[n];
      if (!(Number(r[0]) <= v && v <= Number(r[1]))) {
        warnings.push(`${n} = ${shown[n] ?? v.toPrecision(8)} is outside the record's stated range [${r[0]}, ${r[1]}]: the stated accuracy does not cover this point`);
      }
    }
  }

  /**
   * Find the parameter value at which the record's input function equals the value given.
   * Only when the record states the parameter's range and the function crosses the wanted
   * value exactly once on a 129-point scan of it.
   */
  private solveParameter(param: string, names: string[], symbols: Dict, fillInputs: (env: Record<string, number>) => Record<string, number>,
    user: Record<string, number>, env: Record<string, number>, deadline: Deadline, warnings: string[]): { value: number; method: string } {
    const rng = symbols[param]?.range;
    if (!Array.isArray(rng) || rng.length !== 2) throw refused(`the record states no range for ${param}, so it cannot be solved for`, `give ${param} directly`);
    const name = names[0];
    const wanted = user[name];
    const lo = Number(rng[0]), hi = Number(rng[1]);
    const valueOf = (n: string, p: number) => fillInputs({ ...env, [param]: p })[n];
    const g = (p: number) => valueOf(name, p) - wanted;
    const n = 128;
    const xs = Array.from({ length: n + 1 }, (_, i) => lo + (hi - lo) * i / n);
    const gs = xs.map((x) => { deadline.check(); return g(x); });
    let brackets: [number, number][] = [];
    for (let i = 0; i < n; i++) if ((gs[i] > 0) !== (gs[i + 1] > 0) || gs[i] === 0) brackets.push([xs[i], xs[i + 1]]);
    if (gs[n] === 0 && !brackets.length) brackets = [[xs[n - 1], xs[n]]];
    if (!brackets.length) {
      throw invalid(`${name} = ${wanted.toPrecision(12)} is not reached anywhere on the record's range of ${param} [${rng[0]}, ${rng[1]}]`,
        `check the unit of ${name}, or give ${param} directly`);
    }
    if (brackets.length > 1) {
      throw refused(`${name} takes this value at more than one ${param} in the record's range, so the answer would be ambiguous`, `give ${param} directly`);
    }
    let [a, b] = brackets[0];
    let fa = g(a);
    let root = 0.5 * (a + b);
    for (let i = 0; i < 200; i++) {
      deadline.check();
      root = 0.5 * (a + b);
      const fm = g(root);
      if (fm === 0 || Math.abs(b - a) <= 4e-16 * Math.max(1, Math.abs(root))) break;
      if ((fm > 0) === (fa > 0)) { a = root; fa = fm; } else { b = root; }
    }
    for (const other of names.slice(1)) {
      const got = valueOf(other, root);
      const scale = Math.max(Math.abs(got), Math.abs(user[other]));
      if (scale > 0 && Math.abs(got - user[other]) / scale > 1e-6) warnings.push(`${other} as given is not consistent with ${name} (they are tied through ${param})`);
    }
    return { value: root, method: `solved ${name}(${param}) = ${name} on the record's range of ${param} (one crossing found on a 129-point scan)` };
  }

  /**
   * Check the form against the record's own test values, at up to five points spread over them.
   * A point counts as checked only when its inputs, its reference value and the value computed there
   * are all inside double-precision range. A point outside that range is "not checked": it is never
   * a pass. Points whose reference value is outside the range are left out before choosing (and
   * counted); a chosen point whose computed value runs out of range is counted as not checked too.
   * `complete` is true only when every test point on record was within range and every chosen one
   * was checked.
   */
  private selfCheck(part: Dict, targetArgs: string[], runTarget: (env: Record<string, number>) => number,
    fillInputs: (env: Record<string, number>) => Record<string, number>, constValues: Record<string, number>, deadline: Deadline, guard: RangeGuard): Dict {
    const tests: Dict[] = (Array.isArray(part.test_values) ? part.test_values : []).filter((t: unknown) => !!t && typeof t === "object" && !!(t as Dict).at && typeof (t as Dict).at === "object");
    if (!tests.length) return { passed: null, points: 0, of: 0, note: "no test values on record" };
    const n = tests.length;
    // which points double precision can represent at all: decided from the text, before anything is computed
    const usable: number[] = [];
    let unreadable = 0;
    for (let i = 0; i < n; i++) {
      const kinds = [referenceKind(tests[i].value), ...Object.values(tests[i].at).map(referenceKind)];
      if (kinds.includes("unreadable")) unreadable++;
      else if (!kinds.includes("out of range")) usable.push(i);
    }
    const outside = n - usable.length - unreadable;
    if (!usable.length) {
      if (outside) return { passed: null, points: 0, of: n, outside_range: outside, complete: false, reason: "out of range", note: `all ${outside} test values on record are outside double-precision range` };
      return { passed: null, points: 0, of: n, reason: "unusable", note: "the record's test values could not be read" };
    }
    const m = usable.length;
    const picks = [...new Set([0, Math.floor(m / 4), Math.floor(m / 2), Math.floor(3 * m / 4), m - 1])].sort((x, y) => x - y).map((k) => usable[k]);
    const tolerance = 1e-9;
    // Every chosen point must be reached: the worst difference over all of them decides, and a
    // check cut short by the time limit proves nothing, however well the points reached agreed.
    let worst = 0, done = 0, notChecked = 0, outOfTime = false, missed = false, beyond = 0;
    for (const i of picks) {
      const t = tests[i];
      try {
        const env: Record<string, number> = { ...constValues };
        for (const [k, v] of Object.entries(t.at)) env[k] = readNumber(k, v);
        guard.reset();
        fillInputs(env);
        for (const arg of targetArgs) if (!(arg in env)) throw invalid("test point lacks a value");
        const got = runTarget(env);
        if (!judge(got, guard).ok) { notChecked++; continue; }      // the computed value ran out of range: not a pass
        const want = readNumber("value", t.value);
        const scale = Math.max(Math.abs(got), Math.abs(want));
        const diff = scale === 0 ? 0 : Math.abs(got - want) / scale;
        worst = Number.isNaN(diff) ? Infinity : Math.max(worst, diff);
        const stated = rowTolerance(t);                              // a row that states 12 digits cannot fault the 13th
        if (!(diff <= stated)) beyond = worst;
        if (!(diff <= Math.max(tolerance, stated))) missed = true;
        done++;
      } catch (e) {
        if (e instanceof StoodfastError && e.code === "timeout") { outOfTime = true; break; }
        if (e instanceof StoodfastError && (e.code === "invalid_input" || e.code === "refused")) { notChecked++; continue; }
        throw e;
      }
    }
    const shown = Number.isFinite(worst) ? Number(worst.toPrecision(3)) : 1;
    const complete = outside === 0 && unreadable === 0 && notChecked === 0;
    const partial: Dict = complete ? {} : {
      complete: false, not_checked: notChecked, outside_range: outside,
      note: [outside ? `${outside} of the record's ${n} test values are outside double-precision range and cannot be checked here` : "",
        notChecked ? `${notChecked} of the ${picks.length} chosen test points ran out of double-precision range and were not checked` : "",
        unreadable ? `${unreadable} test values could not be read` : ""].filter(Boolean).join("; "),
    };
    if (outOfTime) {
      return { passed: null, points: done, of: n, reason: "timeout", note: `only ${done} of ${picks.length} chosen test points could be checked in the time allowed` };
    }
    if (!done) return { passed: null, points: 0, of: n, ...partial, reason: outside || notChecked ? "out of range" : "unusable", note: partial.note || "the record's test values could not be read" };
    // beyond_stated is for the caller (viaDouble), which takes it out again
    return { passed: !missed, points: done, of: n, max_relative_difference: shown, tolerance, ...(complete ? { complete: true } : partial),
      beyond_stated: missed ? shown : Number(beyond.toPrecision(3)) };
  }

  // ---- one entry point for every adapter --------------------------------
  /** Run an action; throws StoodfastError on failure. */
  async call(name: string, args: unknown = {}): Promise<Envelope & { ok: true }> {
    const action = findAction(name);
    const clean = validateArgs(action.name, args ?? {});
    const [data, citation] = await (this as unknown as Record<string, (a: Dict) => Promise<Out>>)[action.name](clean);
    return { ok: true, action: action.name, data, citation, notice: NOTICE };
  }

  /** Run an action; never throws: failures come back as ok=false. */
  async run(name: string, args: unknown = {}): Promise<Envelope> {
    try {
      return await this.call(name, args);
    } catch (e) {
      if (e instanceof StoodfastError) return { ok: false, action: String(name), error: e.toJSON(), notice: NOTICE };
      if (e instanceof RangeError) return { ok: false, action: String(name), error: { code: "refused", message: "input nested too deeply" }, notice: NOTICE };
      return { ok: false, action: String(name), error: { code: "unavailable", message: `unexpected failure (${(e as Error)?.name ?? "error"})` }, notice: NOTICE };
    }
  }
}
