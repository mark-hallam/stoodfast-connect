/** The shared action spec (spec/actions.json) and constants table, as generated modules. */
import { CONSTANTS_JSON, SPEC_JSON } from "./spec.generated.ts";
import type { Dict, ErrorBody, ErrorCode, Status } from "./types.ts";

export const SPEC: Dict = JSON.parse(SPEC_JSON);
export const CONSTANTS: Record<string, { value: string; from: string }> = JSON.parse(CONSTANTS_JSON).constants;
export const NOTICE: string = SPEC.notice;
export const ID_RE = /^[a-z0-9][a-z0-9-]{0,127}$/;
/** Names of the site's own files beside the records: none is a formula or an audit. */
export const RESERVED_IDS: Set<string> = new Set(SPEC.reserved_ids.ids);

export class StoodfastError extends Error {
  code: ErrorCode;
  hint: string;
  details?: Dict;
  constructor(code: ErrorCode, message: string, hint = "", details?: Dict) {
    super(message);
    this.name = "StoodfastError";
    this.code = code;
    this.hint = hint;
    this.details = details;
  }
  toJSON(): ErrorBody {
    const out: ErrorBody = { code: this.code, message: this.message };
    if (this.hint) out.hint = this.hint;
    if (this.details) out.details = this.details;
    return out;
  }
}

export const invalid = (message: string, hint = "", details?: Dict) => new StoodfastError("invalid_input", message, hint, details);
export const notFound = (message: string, hint = "") => new StoodfastError("not_found", message, hint);
export const refused = (message: string, hint = "", details?: Dict) => new StoodfastError("refused", message, hint, details);
export const unavailable = (message: string, hint = "") => new StoodfastError("unavailable", message, hint);

export function statusInfo(status: Status): { label: string; meaning: string } {
  return SPEC.statuses[status] ?? SPEC.statuses.unknown;
}

/**
 * A formula or claim id: lower-case letters, digits and hyphens only. Everything that
 * becomes part of a URL passes through here, so path characters can never reach one.
 */
export function checkId(value: unknown, what = "id"): string {
  if (typeof value !== "string" || !ID_RE.test(value)) {
    throw invalid(`${what} ${JSON.stringify(String(value).slice(0, 80))} is not a valid Stoodfast id`,
      "ids are lower-case letters, digits and hyphens, for example hall-factor");
  }
  // the name of one of the site's own files (index, catalog, ...): never a record, so nothing is fetched
  if (RESERVED_IDS.has(value)) throw notFound(`no formula or audit has the id ${JSON.stringify(value)}`, "search_formulas finds ids");
  return value;
}

export function findAction(name: string): Dict {
  const found = (SPEC.actions as Dict[]).find((a) => a.name === name || a.cli === name);
  if (!found) throw invalid(`unknown action ${JSON.stringify(String(name).slice(0, 60))}`, "actions: " + SPEC.actions.map((a: Dict) => a.name).join(", "));
  return found;
}

/** Check arguments against the action's input schema (the subset of JSON Schema the spec uses) and fill defaults. */
export function validateArgs(name: string, args: unknown): Dict {
  const schema = findAction(name).inputSchema;
  if (args === null || typeof args !== "object" || Array.isArray(args)) throw invalid("arguments must be an object");
  const props: Dict = schema.properties ?? {};
  const out: Dict = {};
  for (const [key, raw] of Object.entries(args as Dict)) {
    if (!Object.prototype.hasOwnProperty.call(props, key)) {
      throw invalid(`unknown argument ${JSON.stringify(key.slice(0, 60))} for ${name}`, "arguments: " + Object.keys(props).join(", "));
    }
    if (raw === null || raw === undefined) continue;
    out[key] = checkValue(key, raw, props[key]);
  }
  for (const key of schema.required ?? []) {
    if (!(key in out)) throw invalid(`missing argument '${key}' for ${name}`);
  }
  for (const [key, p] of Object.entries(props)) {
    if (!(key in out) && "default" in (p as Dict)) out[key] = (p as Dict).default;
  }
  return out;
}

function checkValue(key: string, input: unknown, p: Dict): unknown {
  const types: string[] = Array.isArray(p.type) ? p.type : [p.type];
  let value = input;
  if (types.includes("integer") && typeof value === "string" && /^-?[0-9]{1,9}$/.test(value)) value = Number(value);
  if (types.includes("boolean") && (value === "true" || value === "false")) value = value === "true";
  const ok = types.some((t) =>
    (t === "string" && typeof value === "string") ||
    (t === "boolean" && typeof value === "boolean") ||
    (t === "integer" && typeof value === "number" && Number.isInteger(value)) ||
    (t === "number" && typeof value === "number" && Number.isFinite(value)) ||
    (t === "object" && value !== null && typeof value === "object" && !Array.isArray(value)) ||
    (t === "array" && Array.isArray(value)));
  if (!ok) throw invalid(`argument '${key}' must be of type ${JSON.stringify(p.type)}`);
  if (typeof value === "string") {
    if (value.length > (p.maxLength ?? 100_000)) throw invalid(`argument '${key}' is too long (limit ${p.maxLength} characters)`);
    if (p.pattern && !new RegExp(p.pattern).test(value)) {
      throw invalid(`argument '${key}' has an invalid form`, "ids are lower-case letters, digits and hyphens, for example hall-factor");
    }
  }
  if (p.enum && !p.enum.includes(value)) throw invalid(`argument '${key}' must be one of ${JSON.stringify(p.enum)}`);
  if (typeof value === "number" && types.includes("integer")) {
    if (p.minimum !== undefined && value < p.minimum) throw invalid(`argument '${key}' must be at least ${p.minimum}`);
    if (p.maximum !== undefined && value > p.maximum) throw invalid(`argument '${key}' must be at most ${p.maximum}`);
  }
  if (value !== null && typeof value === "object" && !Array.isArray(value) && Object.keys(value as Dict).length > (p.maxProperties ?? 10_000)) {
    throw invalid(`argument '${key}' has too many entries (limit ${p.maxProperties})`);
  }
  if (Array.isArray(value) && p.items?.enum) {
    for (const v of value) if (!p.items.enum.includes(v)) throw invalid(`argument '${key}' items must be among ${JSON.stringify(p.items.enum)}`);
  }
  return value;
}
