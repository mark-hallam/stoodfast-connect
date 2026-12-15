/** Shapes shared by every part of the package. */

export type Status = "proven" | "measured" | "exact" | "machine-checked" | "reported" | "proven-in-part" | "checked" | "unknown";

export type ErrorCode =
  | "invalid_input" | "not_found" | "refused" | "unavailable" | "needs_mpmath" | "timeout" | "evaluation_failed";

/** Where an answer came from: enough to cite it and to check it. */
export interface Citation {
  source: "Stoodfast";
  /** The JSON document the answer was read from. */
  url?: string;
  /** The human page, when there is one. */
  page?: string;
  /** The formula fingerprint from the record, when the result is about one record. */
  fingerprint: string | null;
  /** The record's version on the site, when the record states one. */
  record_version?: string;
  /** SHA-256 of the exact bytes served at `url`. */
  content_sha256: string;
  /** ISO date the bytes were fetched from stoodfast.com. */
  retrieved: string;
  origin: "live" | "cache" | "snapshot";
  /** SPDX id of the data licence. */
  license: string;
  license_url: string;
  /** The attribution line to reproduce. */
  attribution: string;
}

export interface ErrorBody {
  code: ErrorCode;
  message: string;
  hint?: string;
  details?: Record<string, unknown>;
}

export interface Ok<T = any> {
  ok: true;
  action: string;
  data: T;
  citation: Citation;
  notice: string;
}

export interface Failed {
  ok: false;
  action: string;
  error: ErrorBody;
  notice: string;
}

/** The envelope every action returns. */
export type Envelope<T = any> = Ok<T> | Failed;

export interface Accuracy {
  id: string;
  title?: string;
  status: Status;
  status_label: string;
  status_meaning: string;
  kind: string | null;
  /** Relative fraction (multiply by 100 for percent), or null. */
  value: number | null;
  value_text: string | null;
  unit: string | null;
  basis: string;
  quote: string;
  evidence_url: string | null;
  evidence: { kind: string; url: string }[];
  [more: string]: unknown;
}

export interface SearchHit {
  id: string;
  title: string;
  computes: string;
  fields: string[];
  accuracy: { status: Status; text: string | null; basis: string };
  score: number;
  /** Share of the query's words this formula matches; below 1 is a partial match. */
  coverage: number;
  json: string;
  page: string;
  matched_symbol?: string;
}

export interface SearchArgs {
  query?: string;
  field?: string;
  symbol?: string;
  quantity?: string;
  status?: Exclude<Status, "unknown">;
  limit?: number;
  offset?: number;
}

export interface EvaluateArgs {
  id: string;
  inputs: Record<string, number | string>;
  form?: "auto" | "exact" | "most_exact";
  digits?: number;
}

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type Dict = Record<string, any>;
