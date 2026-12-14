/**
 * Where the bytes come from: stoodfast.com over fetch, with a small in-memory cache.
 * Every document is addressed by its path on the site and comes back with its URL,
 * the SHA-256 of the exact bytes and the date they were fetched.
 */
import { invalid, notFound, unavailable } from "./spec.ts";

export const DEFAULT_BASE_URL = "https://stoodfast.com";
const PATH_RE = /^(?:[a-z0-9][a-z0-9-]{0,127}\.(?:json|txt)|(?:formulas|formulas\/pure|formulas\/fields|formulas\/aliases|formulas\/keywords|formulas\/symbols|formulas\/alpha|formulas\/quantities|claims|published-claims|agents|verify)\/[a-z0-9][a-z0-9-]{0,127}(?:\.[0-9]{1,3})?(?:\.csl)?\.(?:json|txt|bib))$/;

export interface Doc {
  path: string;
  url: string;
  text: string;
  sha256: string;
  /** ISO date the bytes were fetched from the site. */
  retrieved: string;
  origin: "live" | "cache";
}

export interface StoreOptions {
  /** Default https://stoodfast.com. Plain http is accepted for localhost only. */
  baseUrl?: string;
  /** A fetch implementation (default: the global one). */
  fetch?: typeof fetch;
  /** How long a fetched document is reused, in milliseconds. Default 10 minutes (the site's own max-age). */
  cacheTtlMs?: number;
  /** Largest response accepted, in bytes. Default 8 MiB. */
  maxBytes?: number;
  /** Most documents kept in memory. Default 300. */
  maxEntries?: number;
  /** Request timeout in milliseconds. Default 15 s. */
  timeoutMs?: number;
  /** The URL shown in citations when the bytes are read through a mirror or a test server. */
  citeBaseUrl?: string;
}

export function checkPath(path: unknown): string {
  if (typeof path !== "string" || !PATH_RE.test(path)) throw invalid(`path ${JSON.stringify(String(path).slice(0, 80))} is not a Stoodfast document path`);
  return path;
}

/**
 * Parse JSON from the site. Strict JSON first. Some site files have carried the bare tokens
 * Infinity or NaN (which Python writes and JSON forbids); those tokens, outside strings, are
 * read as null so that one such number cannot make a whole record unreadable.
 */
export function parseSiteJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch (first) {
    let out = "";
    let inString = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (inString) {
        out += ch;
        if (ch === "\\") { out += text[++i] ?? ""; } else if (ch === '"') inString = false;
        continue;
      }
      if (ch === '"') { inString = true; out += ch; continue; }
      const token = ["-Infinity", "Infinity", "NaN"].find((t) => text.startsWith(t, i));
      if (token) { out += "null"; i += token.length - 1; continue; }
      out += ch;
    }
    if (out === text) throw first;
    return JSON.parse(out);
  }
}

export async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", bytes as unknown as ArrayBuffer);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

interface Entry {
  at: number;
  /** null: the site has no such file */
  text: string | null;
  bytes?: Uint8Array;
  sha256?: string;
  retrieved: string;
  json?: unknown;
  parsed?: boolean;
  served?: boolean;
}

const checkedPaths = new Set<string>();

export class Store {
  readonly baseUrl: string;
  readonly citeBaseUrl: string;
  private fetchFn: typeof fetch;
  private ttl: number;
  private maxBytes: number;
  private maxEntries: number;
  private timeoutMs: number;
  private cache = new Map<string, Entry>();
  private pending = new Map<string, Promise<Entry>>();
  /** Number of requests sent to the site (for tests and diagnostics). */
  requests = 0;

  constructor(options: StoreOptions = {}) {
    this.baseUrl = (options.baseUrl ?? DEFAULT_BASE_URL).replace(/\/+$/, "");
    let parsed: URL;
    try { parsed = new URL(this.baseUrl); } catch { throw invalid("base URL is not a URL"); }
    const local = ["127.0.0.1", "localhost", "[::1]"].includes(parsed.hostname);
    if (parsed.protocol !== "https:" && !(parsed.protocol === "http:" && local)) {
      throw invalid("base URL must be https (plain http is accepted for localhost only)");
    }
    this.citeBaseUrl = (options.citeBaseUrl ?? this.baseUrl).replace(/\/+$/, "");
    const f = options.fetch ?? globalThis.fetch;
    if (typeof f !== "function") throw unavailable("no fetch implementation is available");
    this.fetchFn = options.fetch ?? ((input, init) => globalThis.fetch(input, init));
    this.ttl = options.cacheTtlMs ?? 600_000;
    this.maxBytes = options.maxBytes ?? 8 * 1024 * 1024;
    this.maxEntries = options.maxEntries ?? 300;
    this.timeoutMs = options.timeoutMs ?? 15_000;
  }

  url(path: string): string {
    return `${this.citeBaseUrl}/${this.check(path)}`;
  }

  private check(path: string): string {
    if (checkedPaths.has(path)) return path;
    checkPath(path);
    if (checkedPaths.size < 5000) checkedPaths.add(path);
    return path;
  }

  /** The file as fetched (or remembered): no hashing and no parsing yet, so a caller pays only for what it uses. */
  private load(path: string): Promise<Entry> {
    this.check(path);
    const hit = this.cache.get(path);
    if (hit && Date.now() - hit.at < this.ttl) return Promise.resolve(hit);
    let job = this.pending.get(path);
    if (!job) {
      job = this.fetchEntry(path).finally(() => this.pending.delete(path));
      this.pending.set(path, job);
    }
    return job;
  }

  private async fetchEntry(path: string): Promise<Entry> {
    const target = `${this.baseUrl}/${path}`;
    const controller = typeof AbortController === "function" ? new AbortController() : undefined;
    const timer = controller ? setTimeout(() => controller.abort(), this.timeoutMs) : undefined;
    let response: Response;
    this.requests += 1;
    try {
      response = await this.fetchFn(target, {
        headers: { Accept: "application/json, text/plain;q=0.9" },
        redirect: "manual",                    // the site serves these paths directly; a redirect is not followed
        signal: controller?.signal,
      });
    } catch (e) {
      throw unavailable(`could not reach ${this.baseUrl}: ${(e as Error)?.name ?? "network error"}`);
    } finally {
      if (timer) clearTimeout(timer);
    }
    const retrieved = new Date().toISOString().slice(0, 10);
    if (response.status === 404 || response.status === 410) {
      return this.remember(path, { at: Date.now(), text: null, retrieved });       // remembered, so it is not asked for again
    }
    if (!response.ok) throw unavailable(`stoodfast.com answered HTTP ${response.status} for ${path}`);
    const declared = Number(response.headers.get("content-length") ?? "0");
    if (declared > this.maxBytes) throw unavailable(`${path} is larger than ${this.maxBytes} bytes; refused`);
    const bytes = new Uint8Array(await response.arrayBuffer());
    if (bytes.byteLength > this.maxBytes) throw unavailable(`${path} is larger than ${this.maxBytes} bytes; refused`);
    return this.remember(path, { at: Date.now(), text: new TextDecoder("utf-8").decode(bytes), bytes, retrieved });
  }

  private remember(path: string, entry: Entry): Entry {
    if (this.cache.size >= this.maxEntries) {
      const oldest = this.cache.keys().next().value;
      if (oldest !== undefined) this.cache.delete(oldest);
    }
    this.cache.delete(path);
    this.cache.set(path, entry);
    return entry;
  }

  /** Parsed once, then kept. A file that is not JSON is dropped from the cache and reported as unavailable. */
  private parse(path: string, entry: Entry): unknown {
    if (!entry.parsed) {
      try {
        entry.json = parseSiteJson(entry.text!);
      } catch {
        if (this.cache.get(path) === entry) this.cache.delete(path);
        throw unavailable(`${path} from the site is not valid JSON`);
      }
      entry.parsed = true;
    }
    return entry.json;
  }

  private async doc(path: string, entry: Entry): Promise<Doc> {
    if (path.endsWith(".json")) this.parse(path, entry);            // never hand on, or cite, a JSON file that is not JSON
    entry.sha256 ??= await sha256Hex(entry.bytes!);
    const origin = entry.served ? "cache" : "live";
    entry.served = true;
    return { path, url: this.url(path), text: entry.text!, sha256: entry.sha256, retrieved: entry.retrieved, origin };
  }

  /** The document at `path`, with the SHA-256 of its exact bytes; throws not_found when the site has no such file. */
  async read(path: string): Promise<Doc> {
    const doc = await this.tryRead(path);
    if (!doc) throw notFound(`${path} is not in Stoodfast`, "use search_formulas to find a formula id");
    return doc;
  }

  /** The document, or null when the site has no such file (a 404 is remembered for the cache time). */
  async tryRead(path: string): Promise<Doc | null> {
    const entry = await this.load(path);
    return entry.text === null ? null : this.doc(path, entry);
  }

  async readJson<T = any>(path: string): Promise<[T, Doc]> {
    const entry = await this.load(path);
    if (entry.text === null) throw notFound(`${path} is not in Stoodfast`, "use search_formulas to find a formula id");
    const doc = await this.doc(path, entry);
    return [this.parse(path, entry) as T, doc];
  }

  /** [object, Doc] or [null, null]: for files the site may or may not serve. */
  async tryJson<T = any>(path: string): Promise<[T, Doc] | [null, null]> {
    try {
      const entry = await this.load(path);
      if (entry.text === null) return [null, null];
      const doc = await this.doc(path, entry);
      return [this.parse(path, entry) as T, doc];
    } catch {
      return [null, null];
    }
  }

  /** The parsed file, or null when it is absent or unreadable. No hash is computed: for index files that are read, not cited. */
  async json<T = any>(path: string): Promise<T | null> {
    try {
      const entry = await this.load(path);
      return entry.text === null ? null : (this.parse(path, entry) as T);
    } catch {
      return null;
    }
  }

  /** The file's text, or null. Neither hashed nor parsed. */
  async text(path: string): Promise<string | null> {
    try {
      return (await this.load(path)).text;
    } catch {
      return null;
    }
  }

  /** Forget everything held in memory. */
  clear(): void {
    this.cache.clear();
  }
}
