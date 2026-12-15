"""One unambiguous accuracy object per formula.

Order of trust:
1. the record's own unified ``accuracy`` object, when the site provides one;
2. ``provenance.claim_status`` (a lab's report or a machine-checked claim is
   never shown as plain "exact", whatever the catalogue summary says);
3. the catalogue's error summary (the site's headline: proven / measured / exact);
4. the record's own fields when no catalogue entry is at hand.

A measured figure is never promoted to proven here.
"""
from __future__ import annotations

from typing import Optional

from . import spec


def normalise_status(text) -> Optional[str]:
    """Map the site's wording onto the six statuses of the spec."""
    if not isinstance(text, str):
        return None
    t = text.strip().lower()
    if not t:
        return None
    if t.startswith("reported") or "not independently confirmed" in t:
        return "reported"
    if "machine-checked" in t or "machine checked" in t:
        return "machine-checked"
    if t.startswith("proven in part"):
        return "proven-in-part"                      # a statement proven on a window only: never plain "proven"
    if t.startswith("checked"):
        return "checked"                             # "checked, not a proof": evidence only
    if "not proven" in t or "unproven" in t or "not yet" in t or "not a proof" in t:
        return None
    if t.startswith("proven") or t == "proved":
        return "proven"
    if t.startswith("measured") or t.startswith("agrees with measurement"):
        return "measured"
    if t.startswith("exact"):
        return "exact"
    return None


EXACT_AS_WRITTEN = "exact as written"


def as_written(text):
    """The one place the bare word is replaced: an accuracy text that says only "exact" reads "exact as written".
    The site is moving to that wording; until every copy of it has, the connector says it for the site. Any other
    text is returned unchanged."""
    return EXACT_AS_WRITTEN if isinstance(text, str) and text.strip().lower() == "exact" else text


def _pct(x) -> Optional[str]:
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return None
    return f"{x * 100:.2g}%"


def _evidence(record: dict) -> list:
    out = []
    mef = record.get("most_exact_formula") or {}
    if mef.get("record"):
        out.append({"kind": "judged record", "url": mef["record"]})
    if mef.get("record_raw"):
        out.append({"kind": "ledger entry", "url": mef["record_raw"]})
    prov = record.get("provenance") or {}
    if prov.get("source"):
        out.append({"kind": "report by " + str(prov.get("lab") or "its authors"), "url": prov["source"]})
    lean_statement = (prov.get("lean") or {}).get("statement_file")
    if lean_statement:
        out.append({"kind": "Lean statement", "url": lean_statement})
    lean = record.get("lean") or {}
    for link in (lean.get("links") or [])[:3]:
        if lean.get("repository") and lean.get("commit") and link.get("lean_file"):
            out.append({"kind": "Lean proof (" + str(link.get("kind") or "") + ")",
                        "url": f"{lean['repository']}/blob/{lean['commit']}/{link['lean_file']}"})
    checked = record.get("checked") or {}
    if checked.get("spec"):
        out.append({"kind": "specification", "url": checked["spec"]})
    code = (record.get("exact_definition") or {}).get("code")
    if code and not any(e["url"] == code for e in out):
        out.append({"kind": "exact definition source", "url": code})
    if record.get("page"):
        out.append({"kind": "formula page", "url": record["page"]})
    return [e for e in out if isinstance(e.get("url"), str) and e["url"].startswith("https://")]


def accuracy_of(record: dict, catalog_entry: Optional[dict] = None) -> dict:
    mef = record.get("most_exact_formula") or {}
    peb = record.get("proven_error_bound") or {}
    prov = record.get("provenance") or {}
    cat = (catalog_entry or {}).get("error") or {}
    site = record.get("accuracy") if isinstance(record.get("accuracy"), dict) else None
    unit = record.get("error_unit") or spec.load()["error_unit"]

    status, kind, value, text, basis = None, None, None, None, None
    if site:
        status = normalise_status(site.get("status") or site.get("accuracy_status") or site.get("kind"))
        if status:
            basis = "record accuracy object"
            kind = cat.get("kind") or site.get("kind") or site.get("status")
            value = next((site[k] for k in ("value", "bound", "largest_error") if isinstance(site.get(k), (int, float))
                          and not isinstance(site.get(k), bool)), None)
            text = next((site[k] for k in ("percent_text", "text", "value_text", "bound_text", "largest_error_text")
                         if isinstance(site.get(k), str)), None)
    if not status:
        claim = normalise_status(prov.get("claim_status"))
        if claim in ("reported", "machine-checked"):
            status, kind, basis = claim, prov.get("claim_status"), "record provenance"
    if not status and normalise_status((catalog_entry or {}).get("accuracy_status")):
        # the catalogue's own status column (it says "reported by a lab" where the older error summary said "exact")
        status = normalise_status(catalog_entry["accuracy_status"])
        kind, basis = (catalog_entry["accuracy_status"] if status in ("reported", "machine-checked") else cat.get("kind")), "catalogue summary"
        text = cat.get("text") if status not in ("reported", "machine-checked") else None
        if status == "proven":
            value = cat.get("bound", peb.get("bound"))
        elif status == "measured":
            value = cat.get("largest_error")
    if not status and cat.get("kind"):
        status = normalise_status(cat["kind"])
        kind, basis = cat["kind"], "catalogue summary"
        text = cat.get("text")
        if status == "proven":
            value = cat.get("bound", peb.get("bound"))
        elif status == "measured":
            value = cat.get("largest_error")
    if not status:
        basis = "record fields"
        if peb.get("proven") is True and peb.get("error_status") == "proven" and not peb.get("fixed"):
            status, kind, value, text = "proven", "proven", peb.get("bound"), peb.get("bound_text")
        elif normalise_status(mef.get("error_status")) == "measured":
            status, kind = "measured", mef.get("error_status")
            value, text = mef.get("largest_error"), mef.get("largest_error_text")
        elif (record.get("pure") or {}).get("exact_definition") or (record.get("exact_definition") or {}).get("closed_form_exists"):
            status = "exact"
            kind = "exact closed form" if (record.get("exact_definition") or {}).get("closed_form_exists") else "exact definition only"
            text = EXACT_AS_WRITTEN
    if not status:
        status, basis = "unknown", "nothing on record"
    if status in ("reported", "machine-checked", "proven-in-part", "checked") or (status == "exact" and basis != "record accuracy object"):
        value = None                       # the record's own object may state 0 for exact; nothing else may state a figure
    if status == "exact":
        text = as_written(text) or EXACT_AS_WRITTEN
    if value is not None and not text:
        text = ("<= " if status == "proven" else "") + (_pct(value) or "")

    info = spec.status_info(status)
    out = {
        "id": record.get("id"),
        "title": record.get("title"),
        "status": status,
        "status_label": info["label"],
        "status_meaning": info["meaning"],
        "kind": kind,
        "value": value,
        "value_text": text,
        "unit": unit if value is not None else None,
        "basis": basis,
    }

    # What the figure is about, and where it holds.
    stated_form = site.get("applies_to") if site and isinstance(site.get("applies_to"), str) else None
    if (stated_form == "most_exact_formula" or (stated_form is None and status in ("proven", "measured"))) and mef:
        out["applies_to"] = {"form": "most_exact_formula", "record_id": mef.get("id"), "name": mef.get("name"),
                             "fingerprint": mef.get("fingerprint"), "tuned_numbers": mef.get("tuned_numbers")}
    else:
        out["applies_to"] = {"form": "exact_definition",
                             "fingerprint": ((record.get("pure") or {}).get("exact_definition") or {}).get("fingerprint")}
    if status == "proven":
        out["range"] = peb.get("range")
        out["covers"] = peb.get("covers")
        out["fixed"] = peb.get("fixed") or None
        out["method"] = peb.get("method")
        out["certified"] = peb.get("certified")
        measured = (site or {}).get("measured_value", cat.get("measured_largest_error", mef.get("largest_error")))
        if measured is not None:
            out["measured_largest_error"] = measured
            out["measured_largest_error_text"] = ((site or {}).get("measured_percent_text")
                                                  or cat.get("measured_largest_error_text") or mef.get("largest_error_text"))
    elif status == "measured":
        out["range"] = record.get("in_range")
        out["method"] = mef.get("error_kind")
        out["judged"] = mef.get("judged")
        if peb.get("proven") is True and isinstance(peb.get("bound"), (int, float)):
            # A proved bound exists but the site does not headline it (for example it holds
            # with a variable held fixed). Shown beside the headline, never in place of it.
            out["also_proven"] = {k: peb.get(k) for k in ("bound", "bound_text", "range", "covers", "fixed", "method", "certified")
                                  if peb.get(k) not in (None, {}, "")}
    if site:
        if isinstance(site.get("range"), str) and site["range"]:
            out["range_text"] = site["range"]              # the site's wording of where the figure holds
        for k in ("range", "evidence_url", "method"):
            if site.get(k) and not out.get(k) and not (k == "range" and isinstance(site[k], str)):
                out[k] = site[k]
        if site.get("independent_review"):
            out["independent_review"] = site["independent_review"]
        out["site_accuracy"] = site
    if prov:
        out["provenance"] = {k: prov[k] for k in ("claim_status", "lab", "source", "note") if prov.get(k)}
        lean = prov.get("lean") or {}
        if lean:
            out["provenance"]["lean"] = {k: lean[k] for k in ("present", "covers", "statement_file", "compiled_by_stoodfast")
                                         if lean.get(k) not in (None, "")}
    lean = record.get("lean") or {}
    if lean.get("links"):
        first = lean["links"][0]
        out["lean"] = {"kind": lean.get("best_kind"), "proved": first.get("proved"), "assumed": first.get("assumed"),
                       "not_proved": first.get("not_proved"), "theorems": (first.get("theorems") or [])[:8],
                       "repository": lean.get("repository"), "commit": lean.get("commit")}
    checked = record.get("checked") or {}
    if checked:
        out["review"] = {k: checked[k] for k in ("author", "reviewer", "review", "status", "cross_check") if checked.get(k)}
    evidence = _evidence(record)
    if isinstance(out.get("evidence_url"), str):
        evidence.insert(0, {"kind": "evidence", "url": out["evidence_url"]})
    out["evidence"] = evidence
    out["evidence_url"] = evidence[0]["url"] if evidence else None
    # A statement of mathematics or statistics (a record with a kind): the site's own status wording and the
    # referee's summary are passed on as written; there is no error figure.
    # What the site says beside the status: a sentence to show wherever the status is shown, and the formulas this
    # one approximates (with the audits that say by how much). An "exact" record that approximates another is exact
    # only within its own model, so the note always goes with the word.
    if site and isinstance(site.get("status_note"), str) and site["status_note"].strip():
        out["status_note"] = site["status_note"].strip()
    if site and isinstance(site.get("approximation_of"), list):
        of = [{k: x[k] for k in ("id", "title", "relation", "audits", "note") if x.get(k) not in (None, "", [])}
              for x in site["approximation_of"] if isinstance(x, dict) and isinstance(x.get("id"), str)]
        if of:
            out["approximation_of"] = of
    statement = record.get("status") if isinstance(record.get("status"), dict) and isinstance(record.get("kind"), str) else None
    if statement is not None:
        out["statement"] = {"kind": record["kind"], "site_status": (site or {}).get("status"),
                            "level": (site or {}).get("level") or statement.get("level"),
                            "summary": statement.get("summary"), "not_checked": statement.get("not_checked")}
        if out["statement"]["level"] != "proven" and status == "proven":
            out["status"] = status = "checked"       # the site's rule: proven only if its level says proven
            info = spec.status_info(status)
            out["status_label"], out["status_meaning"] = info["label"], info["meaning"]
        out["value"], out["unit"] = None, None
    out["quote"] = _quote(out)
    return out


def _quote(a: dict) -> str:
    """A sentence an agent can repeat without changing the meaning."""
    if a.get("status_note") and not a.get("statement"):
        # the site's own line for the figure, then its sentence: never the bare status word
        line = a.get("value_text") or _quote({k: v for k, v in a.items() if k != "status_note"})
        return f"{line}. {a['status_note']}"
    s, text = a["status"], a.get("value_text")
    statement = a.get("statement")
    if statement:                                    # quote the referee's summary as written
        said = statement.get("site_status") or a["status_label"]
        return f"{said}: {statement['summary']}" if statement.get("summary") else str(said)
    if s == "proven-in-part":
        return "proven in part: proven on a stated window only, checked beyond it"
    if s == "checked":
        return "checked, not a proof"
    if s == "proven":
        where = ""
        if a.get("range_text"):
            where = " for " + a["range_text"]
        elif isinstance(a.get("range"), dict) and a["range"]:
            where = " for " + ", ".join(f"{k} in [{v[0]}, {v[1]}]" for k, v in a["range"].items()
                                        if isinstance(v, list) and len(v) == 2)
        return f"proven {text} (relative error){where}"
    if s == "measured":
        if a.get("value") is not None:
            return f"measured {text} (largest relative error on the referee's test grid; not a proof)"
        return f"measured: {text}" if text else "measured"
    if s == "exact":
        if str(a.get("kind") or "").startswith("exact definition"):
            return ("exact as written: the exact definition only, with no approximation error inside its own stated model; "
                    "no approximate formula with an error figure is on record")
        return ("exact as written (no approximation error inside the entry's own stated model; says nothing about how well "
                "the model matches nature or another entry)")
    if s == "machine-checked":
        return str(a.get("kind") or "machine-checked by Stoodfast") + " (a lab's result whose formal proof Stoodfast compiled)"
    if s == "reported":
        return str(a.get("kind") or "reported by a lab") + " (a report, not an established result)"
    return "no accuracy on record"


def brief(a: dict) -> dict:
    out = {"status": a["status"], "status_label": a["status_label"], "value": a.get("value"),
           "value_text": a.get("value_text"), "quote": a["quote"]}
    for k in ("status_note", "approximation_of"):
        if a.get(k):
            out[k] = a[k]
    return out
