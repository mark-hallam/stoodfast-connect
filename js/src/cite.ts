/** Citations for a formula record: BibTeX, plain text and CSL-JSON. Same output as python/src/stoodfast/cite.py. */
import type { Citation, Dict } from "./types.ts";

const ESCAPES: Record<string, string> = {
  "\\": "\\textbackslash{}", "&": "\\&", "%": "\\%", "$": "\\$", "#": "\\#", "_": "\\_", "{": "\\{", "}": "\\}",
  "~": "\\textasciitilde{}", "^": "\\textasciicircum{}",
};
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

export function bibtexEscape(text: unknown): string {
  return Array.from(String(text).replace(/[\r\n]/g, " "), (ch) => ESCAPES[ch] ?? ch).join("");
}

function longDate(iso: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso);
  if (!m) return iso;
  return `${Number(m[3])} ${MONTHS[Number(m[2]) - 1] ?? m[2]} ${m[1]}`;
}

export function primarySources(record: Dict): { role: string; text: string }[] {
  const out: { role: string; text: string }[] = [];
  const seen = new Set<string>();
  const add = (role: string, text: unknown) => {
    if (typeof text === "string" && text.trim() && !seen.has(text)) {
      seen.add(text);
      out.push({ role, text: text.slice(0, 600) });
    }
  };
  add("reference", record.checked?.reference);
  add("formula in use", record.formula_in_use?.source);
  add("report", record.provenance?.source);
  for (const step of (record.lineage ?? []).slice(0, 20)) add("lineage: " + String(step.stage ?? "").slice(0, 80), step.source);
  for (const pv of (record.published_values ?? []).slice(0, 5)) add("published value", pv.source);
  return out;
}

export function makeCitation(record: Dict, cit: Citation, accuracyQuote = "", siteAuthor = "Mark Hallam"): Dict {
  const rid: string = record.id ?? "";
  const title: string = record.title || rid;
  const page = cit.page || cit.url || "";
  const retrieved = cit.retrieved || "";
  const year = retrieved.slice(0, 4) || String(new Date().getUTCFullYear());
  const fingerprint = cit.fingerprint || "";
  const lic = cit.license || "";
  const notes = [`Formula record ${rid}`];
  const version = (cit as Dict).record_version;
  if (version) notes.push(`record version ${version}`);
  if (fingerprint) notes.push(`fingerprint ${fingerprint}`);
  if (accuracyQuote) notes.push(`accuracy: ${accuracyQuote}`);
  if (lic) notes.push(`data licence ${lic}`);
  notes.push(`retrieved ${retrieved}`);
  const key = "stoodfast_" + rid.replace(/[^a-z0-9]/g, "_");        // the key of the site's own .bib file: stoodfast_hall_factor
  const parts = siteAuthor.split(" ");
  const family = parts.length > 1 ? parts[parts.length - 1] : siteAuthor;
  const given = parts.length > 1 ? parts.slice(0, -1).join(" ") : "";
  const bibtex =
    `@misc{${key},\n` +
    `  title        = {{${bibtexEscape(title)}}},\n` +
    `  author       = {${bibtexEscape(family)}, ${bibtexEscape(given)}},\n` +
    `  organization = {Stoodfast},\n` +
    `  howpublished = {Stoodfast formula library},\n` +
    `  year         = {${year}},\n` +
    `  url          = {${page}},\n` +
    `  urldate      = {${retrieved}},\n` +
    `  note         = {${bibtexEscape(notes.join("; "))}}\n` +
    `}`;
  const plain = `${siteAuthor}. "${title}." Stoodfast formula library, record ${rid}` +
    (version ? `, record version ${version}` : "") +
    (fingerprint ? `, fingerprint ${fingerprint}` : "") +
    `. ${page} (retrieved ${longDate(retrieved)}).` +
    (accuracyQuote ? ` Accuracy: ${accuracyQuote}.` : "") +
    (lic ? ` Data licence: ${lic}.` : "");
  const csl: Dict = {
    id: key, type: "dataset", title, author: [{ family, given }], publisher: "Stoodfast",
    "container-title": "Stoodfast formula library", URL: page,
  };
  if (/^\d{4}$/.test(year)) csl.issued = { "date-parts": [[Number(year)]] };
  if (/^\d{4}-\d{2}-\d{2}$/.test(retrieved)) csl.accessed = { "date-parts": [retrieved.split("-").map(Number)] };
  csl.note = notes.join("; ");
  if (lic) csl.license = lic;
  const site = record.cite ?? record.citation;
  return {
    bibtex, plain, csl, attribution: cit.attribution, license: lic || null, license_url: cit.license_url,
    primary_sources: primarySources(record),
    site_citation: typeof site === "string" || (site && typeof site === "object") ? site : null,
  };
}
