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

interface Entry { doc: Doc | null; at: number; json?: unknown }

export class Store {
  readonly baseUrl: string;
  readonly citeBaseUrl: string;
  private fetchFn: typeof fetch;
  private ttl: number;
  private maxBytes: number;
  private maxEntries: number;
  private timeoutMs: number;
  private cache = new Map<string, Entry>();
  private pending = new Map<string, Promise<Doc | null>>();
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
    return `${this.citeBaseUrl}/${checkPath(path)}`;
  }

  /** The document at `path`; throws not_found when the site has no such file. */
  async read(path: string): Promise<Doc> {
    const doc = await this.tryRead(path);
    if (!doc) throw notFound(`${path} is not in Stoodfast`, "use search_formulas to find a formula id");
    return doc;
  }

  /** The document, or null when the site has no such file (a 404 is remembered for the cache time). */
  async tryRead(path: string): Promise<Doc | null> {
    checkPath(path);
    const hit = this.cache.get(path);
    if (hit && Date.now() - hit.at < this.ttl) {
      return hit.doc ? { ...hit.doc, origin: "cache" } : null;
    }
    let job = this.pending.get(path);
    if (!job) {
      job = this.fetchDoc(path).finally(() => this.pending.delete(path));
      this.pending.set(path, job);
    }
    return job;
  }

  private async fetchDoc(path: string): Promise<Doc | null> {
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
    if (response.status === 404 || response.status === 410) {
      this.remember(path, null);
      return null;
    }
    if (!response.ok) throw unavailable(`stoodfast.com answered HTTP ${response.status} for ${path}`);
    const declared = Number(response.headers.get("content-length") ?? "0");
    if (declared > this.maxBytes) throw unavailable(`${path} is larger than ${this.maxBytes} bytes; refused`);
    const bytes = new Uint8Array(await response.arrayBuffer());
    if (bytes.byteLength > this.maxBytes) throw unavailable(`${path} is larger than ${this.maxBytes} bytes; refused`);
    const text = new TextDecoder("utf-8").decode(bytes);
    if (path.endsWith(".json")) {
      try { parseSiteJson(text); } catch { throw unavailable(`${path} from the site is not valid JSON`); }
    }
    const doc: Doc = {
      path, url: this.url(path), text, sha256: await sha256Hex(bytes),
      retrieved: new Date().toISOString().slice(0, 10), origin: "live",
    };
    this.remember(path, doc);
    return doc;
  }

  private remember(path: string, doc: Doc | null): void {
    if (this.cache.size >= this.maxEntries) {
      const oldest = this.cache.keys().next().value;
      if (oldest !== undefined) this.cache.delete(oldest);
    }
    this.cache.delete(path);
    this.cache.set(path, { doc, at: Date.now() });
  }

  async readJson<T = any>(path: string): Promise<[T, Doc]> {
    const doc = await this.read(path);
    return [this.parsed(path, doc) as T, doc];
  }

  /** [object, Doc] or [null, null]: for files the site may or may not serve. */
  async tryJson<T = any>(path: string): Promise<[T, Doc] | [null, null]> {
    try {
      const doc = await this.tryRead(path);
      return doc ? [this.parsed(path, doc) as T, doc] : [null, null];
    } catch {
      return [null, null];
    }
  }

  private parsed(path: string, doc: Doc): unknown {
    const entry = this.cache.get(path);
    if (entry && entry.doc && entry.doc.sha256 === doc.sha256) {
      if (entry.json === undefined) entry.json = parseSiteJson(doc.text);
      return entry.json;
    }
    return parseSiteJson(doc.text);
  }

  /** Forget everything held in memory. */
  clear(): void {
    this.cache.clear();
  }
}
