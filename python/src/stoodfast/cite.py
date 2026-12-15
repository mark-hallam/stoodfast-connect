"""Citations for a formula record: BibTeX, plain text and CSL-JSON."""
from __future__ import annotations

import re
from datetime import date

_BIBTEX_ESCAPES = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#", "_": r"\_",
                   "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def bibtex_escape(text) -> str:
    return "".join(_BIBTEX_ESCAPES.get(ch, ch) for ch in str(text).replace("\n", " ").replace("\r", " "))


def _long_date(iso: str) -> str:
    try:
        d = date.fromisoformat(iso[:10])
    except ValueError:
        return iso
    return f"{d.day} {d.strftime('%B')} {d.year}"


def primary_sources(record: dict) -> list:
    """Sources the record itself names. They are quoted as data, exactly as recorded."""
    out, seen = [], set()

    def add(role, text):
        if isinstance(text, str) and text.strip() and text not in seen:
            seen.add(text)
            out.append({"role": role, "text": text[:600]})
    add("reference", (record.get("checked") or {}).get("reference"))
    add("formula in use", (record.get("formula_in_use") or {}).get("source"))
    prov = record.get("provenance") or {}
    add("report", prov.get("source"))
    for step in (record.get("lineage") or [])[:20]:
        add("lineage: " + str(step.get("stage") or "")[:80], step.get("source"))
    for pv in (record.get("published_values") or [])[:5]:
        add("published value", pv.get("source"))
    return out


def citation(record: dict, cit: dict, accuracy_quote: str = "", site_author: str = "Mark Hallam") -> dict:
    """``cit`` is the result's citation block (url, page, fingerprint, retrieved, license, attribution)."""
    rid = record.get("id", "")
    title = record.get("title") or rid
    page = cit.get("page") or cit.get("url")
    retrieved = cit.get("retrieved") or ""
    year = retrieved[:4] or str(date.today().year)
    fingerprint = cit.get("fingerprint") or ""
    lic = cit.get("license") or ""
    note_bits = [f"Formula record {rid}"]
    if cit.get("record_version"):
        note_bits.append(f"record version {cit['record_version']}")
    if fingerprint:
        note_bits.append(f"fingerprint {fingerprint}")
    if accuracy_quote:
        note_bits.append(f"accuracy: {accuracy_quote}")
    if lic:
        note_bits.append(f"data licence {lic}")
    note_bits.append(f"retrieved {retrieved}")
    key = "stoodfast_" + re.sub(r"[^a-z0-9]", "_", rid)          # the key of the site's own .bib file: stoodfast_hall_factor
    family, given = (site_author.split()[-1], " ".join(site_author.split()[:-1])) if " " in site_author else (site_author, "")
    bibtex = (
        f"@misc{{{key},\n"
        f"  title        = {{{{{bibtex_escape(title)}}}}},\n"
        f"  author       = {{{bibtex_escape(family)}, {bibtex_escape(given)}}},\n"
        f"  organization = {{Stoodfast}},\n"
        f"  howpublished = {{Stoodfast formula library}},\n"
        f"  year         = {{{year}}},\n"
        f"  url          = {{{page}}},\n"
        f"  urldate      = {{{retrieved}}},\n"
        f"  note         = {{{bibtex_escape('; '.join(note_bits))}}}\n"
        f"}}"
    )
    plain = (f"{site_author}. \"{title}.\" Stoodfast formula library, record {rid}"
             + (f", record version {cit['record_version']}" if cit.get("record_version") else "")
             + (f", fingerprint {fingerprint}" if fingerprint else "")
             + f". {page} (retrieved {_long_date(retrieved)})."
             + (f" Accuracy: {accuracy_quote}." if accuracy_quote else "")
             + (f" Data licence: {lic}." if lic else ""))
    csl = {
        "id": key, "type": "dataset", "title": title,
        "author": [{"family": family, "given": given}],
        "publisher": "Stoodfast", "container-title": "Stoodfast formula library",
        "URL": page, "issued": {"date-parts": [[int(year)]]} if year.isdigit() else None,
        "accessed": {"date-parts": [[int(p) for p in retrieved.split("-")]]} if re.fullmatch(r"\d{4}-\d{2}-\d{2}", retrieved) else None,
        "note": "; ".join(note_bits), "license": lic or None,
    }
    return {"bibtex": bibtex, "plain": plain, "csl": {k: v for k, v in csl.items() if v is not None},
            "attribution": cit.get("attribution"), "license": lic or None, "license_url": cit.get("license_url"),
            "primary_sources": primary_sources(record),
            "site_citation": next((record[k] for k in ("cite", "citation") if isinstance(record.get(k), (dict, str))), None)}
