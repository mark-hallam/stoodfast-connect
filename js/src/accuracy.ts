/**
 * One unambiguous accuracy object per formula. The same rules as
 * python/src/stoodfast/accuracy.py. Order of trust:
 *   1. the record's own unified `accuracy` object, when the site provides one;
 *   2. `provenance.claim_status` (a lab's report or a machine-checked claim is never
 *      shown as plain "exact", whatever the catalogue summary says);
 *   3. the catalogue's error summary (the site's headline);
 *   4. the record's own fields when no catalogue entry is at hand.
 * A measured figure is never promoted to proven here.
 */
import { SPEC, statusInfo } from "./spec.ts";
import type { Accuracy, Dict, Status } from "./types.ts";

export function normaliseStatus(text: unknown): Status | null {
  if (typeof text !== "string") return null;
  const t = text.trim().toLowerCase();
  if (!t) return null;
  if (t.startsWith("reported") || t.includes("not independently confirmed")) return "reported";
  if (t.includes("machine-checked") || t.includes("machine checked")) return "machine-checked";
  if (t.startsWith("proven in part")) return "proven-in-part";      // a statement proven on a window only: never plain "proven"
  if (t.startsWith("checked")) return "checked";                    // "checked, not a proof": evidence only
  if (t.includes("not proven") || t.includes("unproven") || t.includes("not yet") || t.includes("not a proof")) return null;
  if (t.startsWith("proven") || t === "proved") return "proven";
  if (t.startsWith("measured") || t.startsWith("agrees with measurement")) return "measured";
  if (t.startsWith("exact")) return "exact";
  return null;
}

const isNum = (x: unknown): x is number => typeof x === "number" && Number.isFinite(x);
const pct = (x: number) => `${Number((x * 100).toPrecision(2))}%`;

function evidenceOf(record: Dict): { kind: string; url: string }[] {
  const out: { kind: string; url: unknown }[] = [];
  const mef = record.most_exact_formula ?? {};
  if (mef.record) out.push({ kind: "judged record", url: mef.record });
  if (mef.record_raw) out.push({ kind: "ledger entry", url: mef.record_raw });
  const prov = record.provenance ?? {};
  if (prov.source) out.push({ kind: "report by " + String(prov.lab || "its authors"), url: prov.source });
  if (prov.lean?.statement_file) out.push({ kind: "Lean statement", url: prov.lean.statement_file });
  const lean = record.lean ?? {};
  for (const link of (lean.links ?? []).slice(0, 3)) {
    if (lean.repository && lean.commit && link.lean_file) {
      out.push({ kind: `Lean proof (${link.kind ?? ""})`, url: `${lean.repository}/blob/${lean.commit}/${link.lean_file}` });
    }
  }
  const checked = record.checked ?? {};
  if (checked.spec) out.push({ kind: "specification", url: checked.spec });
  const code = record.exact_definition?.code;
  if (code && !out.some((e) => e.url === code)) out.push({ kind: "exact definition source", url: code });
  if (record.page) out.push({ kind: "formula page", url: record.page });
  return out.filter((e): e is { kind: string; url: string } => typeof e.url === "string" && e.url.startsWith("https://"));
}

export function accuracyOf(record: Dict, catalogEntry?: Dict | null): Accuracy {
  const mef: Dict = record.most_exact_formula ?? {};
  const peb: Dict = record.proven_error_bound ?? {};
  const prov: Dict = record.provenance ?? {};
  const cat: Dict = catalogEntry?.error ?? {};
  const site: Dict | null = record.accuracy && typeof record.accuracy === "object" && !Array.isArray(record.accuracy) ? record.accuracy : null;
  const unit: string = record.error_unit || SPEC.error_unit;

  let status: Status | null = null;
  let kind: string | null = null, value: number | null = null, text: string | null = null, basis = "";
  if (site) {
    status = normaliseStatus(site.status ?? site.accuracy_status ?? site.kind);
    if (status) {
      basis = "record accuracy object";
      kind = cat.kind ?? site.kind ?? site.status ?? null;
      for (const k of ["value", "bound", "largest_error"]) if (value === null && isNum(site[k])) value = site[k];
      for (const k of ["percent_text", "text", "value_text", "bound_text", "largest_error_text"]) if (text === null && typeof site[k] === "string") text = site[k];
    }
  }
  if (!status) {
    const claim = normaliseStatus(prov.claim_status);
    if (claim === "reported" || claim === "machine-checked") {
      status = claim; kind = prov.claim_status; basis = "record provenance";
    }
  }
  if (!status && normaliseStatus(catalogEntry?.accuracy_status)) {
    // the catalogue's own status column (it says "reported by a lab" where the older error summary said "exact")
    status = normaliseStatus(catalogEntry!.accuracy_status);
    const lab = status === "reported" || status === "machine-checked";
    kind = lab ? catalogEntry!.accuracy_status : (cat.kind ?? null);
    basis = "catalogue summary";
    text = lab ? null : (cat.text ?? null);
    if (status === "proven") value = isNum(cat.bound) ? cat.bound : (isNum(peb.bound) ? peb.bound : null);
    else if (status === "measured") value = isNum(cat.largest_error) ? cat.largest_error : null;
  }
  if (!status && cat.kind) {
    status = normaliseStatus(cat.kind);
    kind = cat.kind; basis = "catalogue summary";
    text = cat.text ?? null;
    if (status === "proven") value = isNum(cat.bound) ? cat.bound : (isNum(peb.bound) ? peb.bound : null);
    else if (status === "measured") value = isNum(cat.largest_error) ? cat.largest_error : null;
  }
  if (!status) {
    basis = "record fields";
    const fixed = peb.fixed && Object.keys(peb.fixed).length > 0;
    if (peb.proven === true && peb.error_status === "proven" && !fixed) {
      status = "proven"; kind = "proven"; value = isNum(peb.bound) ? peb.bound : null; text = peb.bound_text ?? null;
    } else if (normaliseStatus(mef.error_status) === "measured") {
      status = "measured"; kind = mef.error_status;
      value = isNum(mef.largest_error) ? mef.largest_error : null; text = mef.largest_error_text ?? null;
    } else if (record.pure?.exact_definition || record.exact_definition?.closed_form_exists) {
      status = "exact";
      kind = record.exact_definition?.closed_form_exists ? "exact closed form" : "exact definition only";
      text = EXACT_AS_WRITTEN;
    }
  }
  if (!status) { status = "unknown"; basis = "nothing on record"; }
  if (status === "reported" || status === "machine-checked" || status === "proven-in-part" || status === "checked"
    || (status === "exact" && basis !== "record accuracy object")) {
    value = null;                        // the record's own object may state 0 for exact; nothing else may state a figure
  }
  if (status === "exact") text = (asWritten(text) as string | null) ?? EXACT_AS_WRITTEN;
  if (value !== null && !text) text = (status === "proven" ? "<= " : "") + pct(value);

  const info = statusInfo(status);
  const out: Accuracy = {
    id: record.id, title: record.title, status, status_label: info.label, status_meaning: info.meaning,
    kind, value, value_text: text, unit: value !== null ? unit : null, basis,
    quote: "", evidence_url: null, evidence: [],
  };
  const statedForm: string | null = site && typeof site.applies_to === "string" ? site.applies_to : null;
  if ((statedForm === "most_exact_formula" || (statedForm === null && (status === "proven" || status === "measured"))) && Object.keys(mef).length) {
    out.applies_to = { form: "most_exact_formula", record_id: mef.id ?? null, name: mef.name ?? null,
      fingerprint: mef.fingerprint ?? null, tuned_numbers: mef.tuned_numbers ?? null };
  } else {
    out.applies_to = { form: "exact_definition", fingerprint: record.pure?.exact_definition?.fingerprint ?? null };
  }
  if (status === "proven") {
    out.range = peb.range ?? null;
    out.covers = peb.covers ?? null;
    out.fixed = peb.fixed && Object.keys(peb.fixed).length ? peb.fixed : null;
    out.method = peb.method ?? null;
    out.certified = peb.certified ?? null;
    const measured = site?.measured_value ?? cat.measured_largest_error ?? mef.largest_error;
    if (measured !== undefined && measured !== null) {
      out.measured_largest_error = measured;
      out.measured_largest_error_text = site?.measured_percent_text || cat.measured_largest_error_text || mef.largest_error_text || null;
    }
  } else if (status === "measured") {
    out.range = record.in_range ?? null;
    out.method = mef.error_kind ?? null;
    out.judged = mef.judged ?? null;
    if (peb.proven === true && isNum(peb.bound)) {
      // A proved bound exists but the site does not headline it (for example it holds with a
      // variable held fixed). Shown beside the headline, never in place of it.
      const also: Dict = {};
      for (const k of ["bound", "bound_text", "range", "covers", "fixed", "method", "certified"]) {
        const v = peb[k];
        if (v === null || v === undefined || v === "" || (typeof v === "object" && !Array.isArray(v) && Object.keys(v).length === 0)) continue;
        also[k] = v;
      }
      out.also_proven = also;
    }
  }
  if (site) {
    if (typeof site.range === "string" && site.range) out.range_text = site.range;     // the site's wording of where the figure holds
    for (const k of ["range", "evidence_url", "method"]) {
      if (site[k] && !out[k] && !(k === "range" && typeof site[k] === "string")) out[k] = site[k];
    }
    if (site.independent_review) out.independent_review = site.independent_review;
    out.site_accuracy = site;
  }
  if (Object.keys(prov).length) {
    const p: Dict = {};
    for (const k of ["claim_status", "lab", "source", "note"]) if (prov[k]) p[k] = prov[k];
    if (prov.lean && Object.keys(prov.lean).length) {
      p.lean = {};
      for (const k of ["present", "covers", "statement_file", "compiled_by_stoodfast"]) {
        if (prov.lean[k] !== null && prov.lean[k] !== undefined && prov.lean[k] !== "") p.lean[k] = prov.lean[k];
      }
    }
    out.provenance = p;
  }
  const lean: Dict = record.lean ?? {};
  if (lean.links?.length) {
    const first = lean.links[0];
    out.lean = { kind: lean.best_kind ?? null, proved: first.proved ?? null, assumed: first.assumed ?? null,
      not_proved: first.not_proved ?? null, theorems: (first.theorems ?? []).slice(0, 8),
      repository: lean.repository ?? null, commit: lean.commit ?? null };
  }
  const checked: Dict = record.checked ?? {};
  if (Object.keys(checked).length) {
    const r: Dict = {};
    for (const k of ["author", "reviewer", "review", "status", "cross_check"]) if (checked[k]) r[k] = checked[k];
    out.review = r;
  }
  const evidence = evidenceOf(record);
  if (typeof out.evidence_url === "string") evidence.unshift({ kind: "evidence", url: out.evidence_url });
  out.evidence = evidence;
  out.evidence_url = evidence.length ? evidence[0].url : null;
  // A statement of mathematics or statistics (a record with a kind): the site's own status wording and the
  // referee's summary are passed on as written; there is no error figure.
  // What the site says beside the status: a sentence to show wherever the status is shown, and the formulas this
  // one approximates (with the audits that say by how much). An "exact" record that approximates another is exact
  // only within its own model, so the note always goes with the word.
  if (site && typeof site.status_note === "string" && site.status_note.trim()) out.status_note = site.status_note.trim();
  if (site && Array.isArray(site.approximation_of)) {
    const of = site.approximation_of.filter((x: Dict) => x && typeof x === "object" && typeof x.id === "string").map((x: Dict) => {
      const item: Dict = {};
      for (const k of ["id", "title", "relation", "audits", "note"]) {
        if (x[k] !== null && x[k] !== undefined && x[k] !== "" && !(Array.isArray(x[k]) && !x[k].length)) item[k] = x[k];
      }
      return item;
    });
    if (of.length) out.approximation_of = of;
  }
  if (record.status && typeof record.status === "object" && typeof record.kind === "string") {
    const level = site?.level ?? record.status.level ?? null;
    out.statement = { kind: record.kind, site_status: site?.status ?? null, level, summary: record.status.summary ?? null,
      not_checked: record.status.not_checked ?? null };
    if (level !== "proven" && out.status === "proven") {            // the site's rule: proven only if its level says proven
      out.status = "checked";
      const checked = statusInfo("checked");
      out.status_label = checked.label;
      out.status_meaning = checked.meaning;
    }
    out.value = null;
    out.unit = null;
  }
  out.quote = quoteOf(out);
  return out;
}

function quoteOf(a: Accuracy): string {
  if (a.status_note && !a.statement) {                              // the site's sentence always goes with the status word
    // the site's own line for the figure, then its sentence: never the bare status word
    return `${a.value_text || quoteOf({ ...a, status_note: undefined })}. ${a.status_note}`;
  }
  const text = a.value_text;
  const statement = a.statement as Dict | undefined;
  if (statement) {                                                  // quote the referee's summary as written
    const said = statement.site_status || a.status_label;
    return statement.summary ? `${said}: ${statement.summary}` : String(said);
  }
  if (a.status === "proven-in-part") return "proven in part: proven on a stated window only, checked beyond it";
  if (a.status === "checked") return "checked, not a proof";
  if (a.status === "proven") {
    let where = "";
    const range = a.range as Dict | null | undefined;
    if (typeof a.range_text === "string" && a.range_text) {
      where = " for " + a.range_text;
    } else if (range && typeof range === "object" && Object.keys(range).length) {
      where = " for " + Object.entries(range).filter(([, v]) => Array.isArray(v) && v.length === 2)
        .map(([k, v]) => `${k} in [${(v as number[])[0]}, ${(v as number[])[1]}]`).join(", ");
    }
    return `proven ${text} (relative error)${where}`;
  }
  if (a.status === "measured") {
    if (a.value !== null) return `measured ${text} (largest relative error on the referee's test grid; not a proof)`;
    return text ? `measured: ${text}` : "measured";
  }
  if (a.status === "exact") {
    if (String(a.kind ?? "").startsWith("exact definition")) {
      return "exact as written: the exact definition only, with no approximation error inside its own stated model; no approximate formula with an error figure is on record";
    }
    return "exact as written (no approximation error inside the entry's own stated model; says nothing about how well the model matches nature or another entry)";
  }
  if (a.status === "machine-checked") return `${a.kind || "machine-checked by Stoodfast"} (a lab's result whose formal proof Stoodfast compiled)`;
  if (a.status === "reported") return `${a.kind || "reported by a lab"} (a report, not an established result)`;
  return "no accuracy on record";
}

export const EXACT_AS_WRITTEN = "exact as written";

/**
 * The one place the bare word is replaced: an accuracy text that says only "exact" reads "exact as written". The
 * site is moving to that wording; until every copy of it has, the connector says it for the site. Any other text is
 * returned unchanged.
 */
export function asWritten<T>(text: T): T | string {
  return typeof text === "string" && text.trim().toLowerCase() === "exact" ? EXACT_AS_WRITTEN : text;
}

export function accuracyBrief(a: Accuracy): Dict {
  const out: Dict = { status: a.status, status_label: a.status_label, value: a.value, value_text: a.value_text, quote: a.quote };
  if (a.status_note) out.status_note = a.status_note;
  if (a.approximation_of) out.approximation_of = a.approximation_of;
  return out;
}
