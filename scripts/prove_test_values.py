#!/usr/bin/env python3
"""Prove the library's test values: every test point of every pure form, in Arb ball arithmetic.

Each record prints test values: inputs, and the value of the form there, to 30 digits. This script evaluates every
one of them with the proven-digits calculator (stoodfast.proven: every step a ball with a rigorous error bound) and
reads the inputs two ways:

    as decimals   the input is the exact decimal number printed (0.1 is one tenth)
    as float64    the input is the float64 value that decimal rounds to (0.1 is 0.1000000000000000055511151231...)

A record whose test values are of version 2 (`test_values_version`: the values belong to the exact decimals printed, and
each row says how many of its digits are known) is read one way only, as decimals, and held to the digits each row states.

For each point and each reading it reports how many of the printed digits are PROVEN correct (the printed value is
within half a unit of that digit of every number in the proven enclosure), whether the printed value is PROVEN wrong
(it is further than that from every number in the enclosure), or why no proof was had.

    python scripts/prove_test_values.py --out DIR                                  the whole library (resumes)
    python scripts/prove_test_values.py --out DIR --only planck-law,ideal-gas-law  some records
    python scripts/prove_test_values.py --out DIR --report-only                    rebuild the report from the resume file

Then a second pass takes the points that have no proof and computes them with mpmath at 40 digits (computed, not
proven): where that differs from the printed value, the record is listed separately, as evidence and not as proof.

Reads the library data the package has (the snapshot installed with it, or the newer copy that `stoodfast update`
fetched) and never the network. Results go to
<out>/test-values.jsonl as they are made (the resume file: a record already there is not computed again), then
<out>/test-values.json and <out>/test-values-report.html are written from it (the second pass keeps its own resume
file, test-values-mpmath.jsonl). Needs python-flint
(pip install 'stoodfast[arb]').
"""
from __future__ import annotations

import argparse
import collections
import datetime
import decimal
import html
import json
import math
import multiprocessing
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python" / "src"))

PRINTED = 30                 # the site prints test values to 30 significant digits (trailing zeros are stripped)
READINGS = (("as_decimals", False), ("as_float64", True))
CTX = decimal.Context(prec=120, Emax=decimal.MAX_EMAX, Emin=decimal.MIN_EMIN)
_SLOW = ("an integral could not", "an integral was enclosed", "timeout")


def digits_proven(printed: str, lower: str, upper: str):
    """(proven, possible): the printed value is within half a unit of digit `proven` of EVERY number in
    [lower, upper], and within half a unit of digit `possible` of SOME number in it (both capped at PRINTED)."""
    p, lo, hi = (CTX.create_decimal(x) for x in (printed, lower, upper))
    if lo == 0 and hi == 0:
        return (PRINTED, PRINTED) if p == 0 else (0, 0)
    far = max(abs(CTX.subtract(p, lo)), abs(CTX.subtract(p, hi)))
    near = decimal.Decimal(0) if lo <= p <= hi else min(abs(CTX.subtract(p, lo)), abs(CTX.subtract(p, hi)))
    lead = max(abs(lo), abs(hi)).adjusted()                       # the place of the leading digit of the true value

    def count(gap):
        if gap == 0:
            return PRINTED
        k = lead + 1 - CTX.multiply(gap, 2).adjusted()            # half a unit of digit k is 0.5 * 10**(lead - k + 1)
        while k > 0 and CTX.multiply(gap, 2) > CTX.scaleb(decimal.Decimal(1), lead - k + 1):
            k -= 1
        return max(0, min(PRINTED, k))
    return count(far), count(near)


def one(job):
    """Every test point of one record's forms, under both readings."""
    fid, digits, limit, give_up_after = job
    from stoodfast import Library, StoodfastError
    from stoodfast.safe_eval import exact_points
    global _LIB
    try:
        lib = _LIB
    except NameError:
        lib = _LIB = Library(mode="offline")
    started = time.time()
    out = {"id": fid, "forms": {}}
    try:
        record, _ = lib._record(fid)
    except StoodfastError as e:
        out["error"] = e.message[:200]
        return out
    for form, part in (("exact", "exact_definition"), ("most_exact", "most_exact_formula")):
        p = (record.get("pure") or {}).get(part)
        if not isinstance(p, dict) or not isinstance((p.get("python") or {}).get("target"), str):
            continue
        tests = [t for t in (p.get("test_values") or []) if isinstance(t, dict) and isinstance(t.get("at"), dict)]
        rows = []
        readings = READINGS[:1] if exact_points(p) else READINGS  # version 2: the inputs are the decimals, nothing else
        slow = {name: 0 for name, _ in readings}                  # failures in a row that each cost the whole time allowed
        for k, t in enumerate(tests):
            row = {"point": k, "printed": str(t.get("value"))}
            if isinstance(t.get("digits"), int):
                row["stated"] = min(t["digits"], PRINTED)
            for name, as_float in readings:
                if give_up_after and slow[name] >= give_up_after:
                    row[name] = {"proven": None, "why": "not attempted: the points before it could not be proven "
                                                        "in the time allowed", "not_attempted": True}
                    continue
                try:
                    data, _c = lib.evaluate_formula(fid, dict(t["at"]), form=form, digits=digits, time_limit=limit,
                                                    backend="arb", _unchecked=True, _as_test_point=as_float)
                except StoodfastError as e:
                    why = e.details.get("not_proven_because") or ("timeout" if e.code == "timeout" else e.message)
                    row[name] = {"proven": None, "why": why[:300]}
                    slow[name] = slow[name] + 1 if (e.code == "timeout" or why.startswith(_SLOW)) else 0
                    continue
                slow[name] = 0
                enc = data["enclosure"]
                entry = {"lower": enc["lower"], "upper": enc["upper"], "bits": data["bits"]}
                if not data["real"]:
                    entry["complex"] = True
                try:
                    entry["proven"], entry["possible"] = digits_proven(row["printed"], enc["lower"], enc["upper"])
                except (decimal.InvalidOperation, ValueError):
                    entry["proven"], entry["why"] = None, "the printed value is not a decimal number"
                row[name] = entry
            rows.append(row)
        out["forms"][form] = {"points": rows, "symbols": sorted((tests[0]["at"] if tests else {}))}
    out["seconds"] = round(time.time() - started, 2)
    return out


def cross_check(job):
    """For the points of one record that have no proof under the float64 reading: the value by mpmath at 40 digits
    (computed, not proven), and how many printed digits it agrees with. Evidence, not proof: it is how a printed
    value that no proof reaches (an integral over an infinite range, say) can still be seen to be off."""
    fid, points, limit = job
    from stoodfast import Library, StoodfastError
    global _LIB
    try:
        lib = _LIB
    except NameError:
        lib = _LIB = Library(mode="offline")
    out = {"id": fid, "forms": {}}
    try:
        record, _ = lib._record(fid)
    except StoodfastError:
        return out
    for form, wanted in points.items():
        part = "exact_definition" if form == "exact" else "most_exact_formula"
        tests = [t for t in ((record.get("pure") or {}).get(part) or {}).get("test_values") or []
                 if isinstance(t, dict) and isinstance(t.get("at"), dict)]
        rows, slow = {}, 0
        for k in wanted:
            if slow >= 3:
                rows[str(k)] = {"agrees": None, "why": "not attempted"}
                continue
            try:
                data, _c = lib.evaluate_formula(fid, dict(tests[k]["at"]), form=form, digits=40, time_limit=limit,
                                                backend="mpmath", _unchecked=True, _as_test_point=True)
                agrees, _possible = digits_proven(str(tests[k].get("value")), data["value"], data["value"])
                rows[str(k)] = {"agrees": agrees, "value": data["value"]}
                err = data.get("integral_error") or 0.0           # mpmath's own estimate of its integrals' relative error
                if err > 0:
                    rows[str(k)]["integral_known_to_digits"] = max(0, int(-math.log10(err)))
                slow = 0
            except StoodfastError as e:
                rows[str(k)] = {"agrees": None, "why": e.code}
                slow = slow + 1 if e.code == "timeout" else 0
            except (decimal.InvalidOperation, ValueError):
                rows[str(k)] = {"agrees": None, "why": "a complex value"}
        out["forms"][form] = rows
    return out


# ------------------------------------------------------------------------------------------------ the summary

def reason_kind(why: str) -> str:
    """One of a few plain kinds for a reason the calculator gave."""
    if why.startswith("not attempted"):
        return "not attempted after three points in a row ran out of time"
    if why.startswith(("timeout", "the proof did not finish")):
        return "ran out of time"
    if why.startswith("an integral over an infinite range"):
        return "an integral over an infinite range (no rigorous bound on its tail here)"
    if why.startswith("an infinite sum"):
        return "an infinite sum (no rigorous bound on its tail here)"
    if why.startswith("a sum whose limits"):
        return "a sum whose count is not a whole number at the test point"
    if why.startswith("a root search") or "has to be solved" in why:
        return "a root search that could not be proven (not real or not analytic near the root, or a multiple root)"
    if why.startswith("an integrand that uses"):
        return "an integrand that is not analytic (mp.re, mp.fabs and the like)"
    if why.startswith("an integral could not be enclosed"):
        return "an integral with a singular point on its path (for example 0/0 at an end point)"
    if why.startswith(("an integral was enclosed only loosely", "an integral that needs more")):
        return "an integral that does not converge fast enough"
    if why.startswith("the enclosure is not finite"):
        return "not defined at the point in ball arithmetic (a division by something that cannot be told from zero)"
    if why.startswith("at ") and "working precision" in why:
        return "the enclosure stays too wide at the highest working precision (a value that cannot be told from zero)"
    if "has no rigorous counterpart" in why:
        return "a function with no rigorous counterpart here"
    return why[:90]


def summarise(results: list, meta: dict, checked: dict = None) -> dict:
    records, wrong, unproven_forms = [], [], []
    checked = checked or {}
    recomputed = collections.Counter()
    differs, unsupported = [], []
    totals = {name: collections.Counter() for name, _ in READINGS}
    hist = {name: collections.Counter() for name, _ in READINGS}
    reasons = {name: collections.Counter() for name, _ in READINGS}
    form_reasons = collections.defaultdict(set)
    points = forms = 0
    for r in sorted(results, key=lambda r: r["id"]):
        for form, body in r.get("forms", {}).items():
            forms += 1
            rows = body["points"]
            points += len(rows)
            rec = {"id": r["id"], "form": form, "points": len(rows)}
            primary = "as_float64" if any("as_float64" in row for row in rows) else "as_decimals"     # what the values belong to
            for name, _ in READINGS:
                rows = [row for row in body["points"] if name in row]
                got = [row[name] for row in rows]
                proven = [g for g in got if g.get("proven") is not None]
                full = sum(1 for row, g in zip(rows, got) if g.get("proven") is not None and g["proven"] >= row.get("stated", PRINTED))
                bad = [(row["point"], row["printed"], g) for row, g in zip(rows, got)
                       if g.get("proven") is not None and g["possible"] < row.get("stated", PRINTED)]
                rec[name] = {"points": len(got), "proven_points": len(proven), "all_printed_digits_proven": full,
                             "fewest_digits_proven": min((g["proven"] for g in proven), default=None),
                             "proven_wrong_points": len(bad),
                             "not_proven_points": len(got) - len(proven)}
                totals[name].update(proven=len(proven), full=full, wrong=len(bad), unproven=len(got) - len(proven))
                for g in proven:
                    d = g["proven"]
                    hist[name]["all 30" if d >= PRINTED else "29" if d == 29 else "20 to 28" if d >= 20 else "16 to 19" if d >= 16
                               else "12 to 15" if d >= 12 else "6 to 11" if d >= 6 else "under 6"] += 1
                for g in got:
                    if g.get("proven") is None:
                        kind = reason_kind(g.get("why") or "")
                        reasons[name][kind] += 1
                        form_reasons[(r["id"], form)].add(kind)
                if name == primary:                               # points with no proof: what mpmath at 40 digits says
                    seen = (checked.get(r["id"]) or {}).get("forms", {}).get(form, {})
                    for row, g in zip(rows, got):
                        c = seen.get(str(row["point"]))
                        if g.get("proven") is not None or c is None:
                            continue
                        known = c.get("integral_known_to_digits")
                        stated = row.get("stated", PRINTED)
                        if c.get("agrees") is not None and known is not None and known < stated - 2:
                            # the second computation repeats the printed value, and itself says the integral is not
                            # known that far: the printed digits beyond that are not supported by anything
                            recomputed["printed to more digits than mpmath says its integral is known to"] += 1
                            unsupported.append({"id": r["id"], "form": form, "point": row["point"], "printed": row["printed"],
                                                "integral_known_to_digits": known, "digits_agreeing": c["agrees"],
                                                "why_no_proof": reason_kind(g.get("why") or "")})
                        elif c.get("agrees") is None:
                            recomputed["could not be recomputed"] += 1
                        elif c["agrees"] >= stated - 1:
                            recomputed["agrees with the printed value to 29 or 30 digits"] += 1
                        else:
                            recomputed["differs from the printed value"] += 1
                            differs.append({"id": r["id"], "form": form, "point": row["point"], "printed": row["printed"],
                                            "mpmath_40_digits": c["value"], "digits_agreeing": c["agrees"],
                                            "why_no_proof": reason_kind(g.get("why") or "")})
                for point, printed, g in bad:
                    wrong.append({"id": r["id"], "form": form, "reading": name, "primary": name == primary, "point": point, "printed": printed,
                                  "digits_proven_correct": g["proven"], "correct_at_most_to_digit": g["possible"],
                                  "proven_lower": g["lower"], "proven_upper": g["upper"]})
            records.append(rec)
    for (fid, form), kinds in sorted(form_reasons.items()):
        unproven_forms.append({"id": fid, "form": form, "why": sorted(kinds)})

    def per_form(name, test):
        return sum(1 for rec in records if rec[name]["points"] and test(rec[name], rec[name]["points"]))
    summary = {
        **meta, "forms": forms, "points": points, "digits_printed": PRINTED,
        "points_read_as_decimals_only": sum(1 for r in results for body in r.get("forms", {}).values()
                                            for row in body["points"] if "as_float64" not in row),
        "readings": {name: {
            "points_proven": totals[name]["proven"],
            "points_with_all_printed_digits_proven_correct": totals[name]["full"],
            "points_proven_wrong_in_a_printed_digit": totals[name]["wrong"],
            "points_not_proven": totals[name]["unproven"],
            "digits_proven_correct": {k: hist[name][k] for k in ("all 30", "29", "20 to 28", "16 to 19", "12 to 15", "6 to 11", "under 6")},
            "forms_with_every_point_proven_correct_in_all_digits": per_form(name, lambda s, n: s["all_printed_digits_proven"] == n),
            "forms_with_every_point_proven": per_form(name, lambda s, n: s["proven_points"] == n),
            "forms_with_some_points_proven": per_form(name, lambda s, n: 0 < s["proven_points"] < n),
            "forms_with_no_point_proven": per_form(name, lambda s, n: s["proven_points"] == 0),
            "forms_with_a_printed_value_proven_wrong": per_form(name, lambda s, n: s["proven_wrong_points"] > 0),
            "not_proven_by_reason": dict(reasons[name].most_common()),
        } for name, _ in READINGS},
    }
    summary["points_with_no_proof_recomputed_with_mpmath"] = dict(recomputed)
    return {"summary": summary, "records": records, "printed_values_proven_wrong": wrong, "forms_not_proven": unproven_forms,
            "not_proven_but_mpmath_differs": differs, "not_proven_and_integral_not_known_to_the_digits_printed": unsupported}


# ------------------------------------------------------------------------------------------------- the report

def esc(x) -> str:
    return html.escape(str(x))


def short(number: str, keep: int = 34) -> str:
    try:                                                          # numbers of ordinary size are written out
        d = CTX.create_decimal(number)
        if d != 0 and -7 <= d.adjusted() <= 20:
            number = format(d, "f")
    except (decimal.InvalidOperation, ValueError):
        pass
    m = re.match(r"^([+-]?[0-9.]+)(e[+-]?[0-9]+)?$", number)
    if not m or len(m.group(1)) <= keep + 2:
        return number
    return m.group(1)[:keep + 2] + "…" + (m.group(2) or "")


def report(doc: dict) -> str:
    s = doc["summary"]
    fl, de = s["readings"]["as_float64"], s["readings"]["as_decimals"]
    n = s["points"]
    exact = n > 0 and s.get("points_read_as_decimals_only") == n     # every test value is of version 2
    if exact:
        fl = de

    def pct(a, b=n):
        return f"{100 * a / b:.1f}%" if b else "0%"

    def bars(reading):
        rows = []
        top = max(reading["digits_proven_correct"].values() or [1]) or 1
        for label, count in reading["digits_proven_correct"].items():
            rows.append(f'<tr><td class="l">{esc(label)}</td><td class="n">{count:,}</td>'
                        f'<td class="bar"><span style="width:{100 * count / top:.1f}%"></span></td></tr>')
        rows.append(f'<tr><td class="l">no proof</td><td class="n">{reading["points_not_proven"]:,}</td>'
                    f'<td class="bar"><span class="grey" style="width:{100 * reading["points_not_proven"] / top:.1f}%"></span></td></tr>')
        return "<table class='hist'>" + "".join(rows) + "</table>"

    def reasons(reading):
        return "".join(f"<tr><td>{esc(k)}</td><td class='n'>{v:,}</td></tr>" for k, v in reading["not_proven_by_reason"].items())

    wrong = doc["printed_values_proven_wrong"]
    wrong_float = [w for w in wrong if w.get("primary", w["reading"] == "as_float64")]
    by_form = collections.OrderedDict()
    for w in wrong_float:
        by_form.setdefault((w["id"], w["form"]), []).append(w)
    wrong_rows = []
    for (fid, form), items in by_form.items():
        worst = min(items, key=lambda w: w["correct_at_most_to_digit"])
        wrong_rows.append(
            f"<tr><td><a href='https://stoodfast.com/formulas/{esc(fid)}/'>{esc(fid)}</a><br><span class='dim'>{esc(form.replace('_', ' '))}</span></td>"
            f"<td class='n'>{len(items)}</td><td class='n'>{worst['correct_at_most_to_digit']}</td>"
            f"<td class='mono'>point {worst['point']}<br>printed&nbsp; {esc(short(worst['printed']))}<br>"
            f"proven&nbsp;&nbsp; {esc(short(worst['proven_lower']))}<br>&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;to&nbsp; {esc(short(worst['proven_upper']))}</td></tr>")
    dec_by_form = collections.Counter((w["id"], w["form"]) for w in wrong if w["reading"] == "as_decimals")
    differs = doc.get("not_proven_but_mpmath_differs") or []
    differs_by_form = collections.OrderedDict()
    for w in differs:
        differs_by_form.setdefault((w["id"], w["form"]), []).append(w)
    differ_rows = []
    for (fid, form), items in differs_by_form.items():
        worst = min(items, key=lambda w: w["digits_agreeing"])
        differ_rows.append(
            f"<tr><td><a href='https://stoodfast.com/formulas/{esc(fid)}/'>{esc(fid)}</a><br><span class='dim'>{esc(form.replace('_', ' '))}</span></td>"
            f"<td class='n'>{len(items)}</td><td class='n'>{worst['digits_agreeing']}</td>"
            f"<td class='mono'>point {worst['point']}<br>printed&nbsp; {esc(short(worst['printed']))}<br>"
            f"mpmath&nbsp;&nbsp; {esc(short(worst['mpmath_40_digits']))}</td><td class='dim'>{esc(worst['why_no_proof'])}</td></tr>")
    recomputed = s.get("points_with_no_proof_recomputed_with_mpmath") or {}
    unsupported = doc.get("not_proven_and_integral_not_known_to_the_digits_printed") or []
    unsupported_by_form = collections.OrderedDict()
    for w in unsupported:
        unsupported_by_form.setdefault((w["id"], w["form"]), []).append(w)
    unsupported_rows = []
    for (fid, form), items in unsupported_by_form.items():
        worst = min(items, key=lambda w: w["integral_known_to_digits"])
        unsupported_rows.append(
            f"<tr><td><a href='https://stoodfast.com/formulas/{esc(fid)}/'>{esc(fid)}</a><br><span class='dim'>{esc(form.replace('_', ' '))}</span></td>"
            f"<td class='n'>{len(items)}</td><td class='n'>{worst['integral_known_to_digits']}</td>"
            f"<td class='mono'>point {worst['point']}<br>printed&nbsp; {esc(short(worst['printed']))}</td></tr>")
    unproven = doc["forms_not_proven"]
    kinds = collections.Counter(k for f in unproven for k in f["why"])
    unproven_rows = "".join(
        f"<tr><td>{esc(kind)}</td><td class='n'>{count}</td><td class='dim'>{esc(', '.join(sorted({f['id'] for f in unproven if kind in f['why']})[:8]))}"
        f"{' …' if count > 8 else ''}</td></tr>" for kind, count in kinds.most_common())
    css = """
    :root{--ink:#1d1d1f;--dim:#6e6e73;--line:#d2d2d7;--bg:#fff;--soft:#f5f5f7;--accent:#0071e3;--warn:#b25000;--bad:#c9302c;--good:#1d7a3e}
    @media (prefers-color-scheme:dark){:root{--ink:#f5f5f7;--dim:#a1a1a6;--line:#424245;--bg:#000;--soft:#1c1c1e;--accent:#2997ff;--warn:#ff9f0a;--bad:#ff453a;--good:#30d158}}
    *{box-sizing:border-box}body{font:17px/1.5 -apple-system,BlinkMacSystemFont,"SF Pro Text","Helvetica Neue",Arial,sans-serif;color:var(--ink);background:var(--bg);margin:0}
    main{max-width:940px;margin:0 auto;padding:48px 22px 80px}h1{font-size:34px;line-height:1.15;margin:0 0 8px;letter-spacing:-.02em}
    h2{font-size:23px;margin:44px 0 10px;letter-spacing:-.01em}p{margin:10px 0}.lede{font-size:20px;color:var(--dim);margin:0 0 26px}
    .cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:18px 0}
    .card{background:var(--soft);border-radius:14px;padding:16px 18px}.card b{display:block;font-size:30px;letter-spacing:-.02em}.card span{color:var(--dim);font-size:14px}
    .good b{color:var(--good)}.bad b{color:var(--bad)}.warn b{color:var(--warn)}
    table{border-collapse:collapse;width:100%;font-size:15px;margin:10px 0}th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}
    th{color:var(--dim);font-weight:600;font-size:13px}.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
    .mono{font:12.5px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace;word-break:break-all}.dim{color:var(--dim);font-size:13px}
    .two{display:grid;grid-template-columns:1fr 1fr;gap:26px}@media(max-width:720px){.two{grid-template-columns:1fr}}
    .hist td{border:0;padding:3px 8px}.hist .l{width:90px;color:var(--dim)}.hist .n{width:70px}.bar span{display:block;height:12px;border-radius:6px;background:var(--accent);min-width:1px}.bar .grey{background:var(--line)}
    .box{border:1px solid var(--line);border-radius:14px;padding:16px 18px;margin:16px 0}a{color:var(--accent);text-decoration:none}
    code{font:13.5px ui-monospace,SFMono-Regular,Menlo,monospace;background:var(--soft);padding:1px 5px;border-radius:5px}
    .scroll{overflow-x:auto}
    """
    counts = sorted({f["id"] for f in unproven if any("count is not a whole number" in k for k in f["why"])})
    proven_share = pct(fl["points_with_all_printed_digits_proven_correct"], max(fl["points_proven"], 1))
    decimal_share = pct(de["points_with_all_printed_digits_proven_correct"], max(de["points_proven"], 1))
    to_16 = de["digits_proven_correct"].get("16 to 19", 0) + de["digits_proven_correct"].get("12 to 15", 0)
    if exact:                                                         # one reading, and each row states its own digits
        cards = f"""<div class="card good"><b>{de['points_with_all_printed_digits_proven_correct']:,}</b><span>points where every digit stated is proven correct</span></div>"""
        decides = f"""<p><b>What this shows.</b> Each test value belongs to the exact decimal inputs printed beside it, and says how
many of its digits are known. At {de['points_proven']:,} points the value was proven again here; at
{de['points_with_all_printed_digits_proven_correct']:,} of them every digit stated is proven correct, and at
{de['points_proven_wrong_in_a_printed_digit']:,} a stated digit is proven wrong.</p>"""
        histograms = f"""<div><p><b>Inputs read as the exact decimals printed</b></p>{bars(de)}</div>"""
        why_columns = f"""<div><p><b>Points</b></p><table>{reasons(de)}</table></div>"""
        wrong_intro = "These values lie outside the proven enclosure by more than half a unit of a digit they state."
        wrong_note = "Every point is in test-values.json."
        unsupported_title = "Points where mpmath's own estimate is short"
        unsupported_intro = ("These points have no proof here. A second computation with mpmath (an arbitrary-precision library) at 40 digits "
                             "repeats the value, while mpmath's own error estimate claims fewer digits for the integral in the form than the row "
                             "states. That is a limit of this second computation: each row says for itself how many of its digits are known, and how.")
        differs_note = ("Where it differs, the printed Python code loses digits at these inputs (the record's python_digits says how many it "
                        "gives), or the second computation is off:")
    else:
        cards = f"""<div class="card good"><b>{fl['points_with_all_printed_digits_proven_correct']:,}</b><span>points where all 30 printed digits are proven correct, inputs read as float64 values</span></div>
 <div class="card warn"><b>{de['points_with_all_printed_digits_proven_correct']:,}</b><span>points where all 30 printed digits are proven correct, inputs read as the decimals printed</span></div>"""
        decides = f"""<p><b>What this decides.</b></p>
<p><b>1. The printed test values belong to the float64 inputs.</b> float64 is the standard 64-bit number format of computers; it
holds about 16 digits, so the input printed as 0.1 is stored as 0.1000000000000000055511151231257827&hellip; Read that way,
{proven_share} of the proven points have all 30 printed digits proven correct.</p>
<p><b>2. Read as the decimals a person sees, they are right to about 16 digits.</b> Only {decimal_share} of the proven points have
all 30 printed digits correct for the exact decimal inputs; {to_16:,} points are right to between 12 and 19 digits and then differ,
because the value printed belongs to a slightly different input.</p>
<p><b>3. So the site has two truthful ways to state its test values.</b> The quick one: say that each value is the value of the
form at the float64 number nearest the input shown. The first-principles one: a test value should be the value of the form at the
number printed on the page, so recompute the values at the exact decimal inputs with the proven calculator, print those, and mark
them proven where a proof exists. The second costs one rebuild of the test values and does not have to be revisited.</p>
<p><b>4. Three lists need a correction in the data</b>, whichever way is chosen: {len(by_form)} forms with a printed digit proven
wrong, {len(unsupported_by_form)} forms printed to more digits than their own integral is known to, and {len(counts)} forms whose
test points give a count that is not a whole number. They are below.</p>"""
        histograms = f"""<div><p><b>Inputs read as float64 values</b></p>{bars(fl)}</div>
 <div><p><b>Inputs read as the decimals printed</b></p>{bars(de)}</div>"""
        why_columns = f"""<div><p><b>Points, float64 reading</b></p><table>{reasons(fl)}</table></div>
 <div><p><b>Points, decimal reading</b></p><table>{reasons(de)}</table></div>"""
        wrong_intro = f"""With the inputs read as float64 values, which is how the site computes them, these printed values lie outside the proven
enclosure by more than half a unit of a printed digit. They are errors in the site's data: the last digits printed are not the
digits of the value."""
        unsupported_title = "Printed to more digits than the integral is known to"
        unsupported_intro = f"""These points have no proof (most are integrals over an infinite range). They were computed a second time with mpmath
(an arbitrary-precision library) at 40 digits, and the second computation repeats the printed value. But mpmath's own error
estimate says the integral in the form is known to fewer digits than the 30 printed: a narrow peak the integrator resolves
poorly, or a slowly decaying tail. Computing the same way twice gives the same digits twice; it does not make them right. The
digits beyond the count shown are not supported, and these records should be recomputed with break points at the peak or by
another method. The Westcott cross-section, already known, is one of them."""
        differs_note = f"""That is a computation, not a proof. Where it differs, the
printed value or the second computation is off, and the record needs a look:"""
        wrong_note = f"""Under the decimal reading {len(dec_by_form):,} forms have at least one printed value that is proven not to be the value at the
decimal inputs to 30 digits. That is point 2 above, not a separate error. Every point is in test-values.json."""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Stoodfast test values, proven</title><style>{css}</style></head><body><main>
<h1>The test values, proven</h1>
<p class="lede">Every test point of every pure form in the Stoodfast library, evaluated in ball arithmetic: a kind of arithmetic
in which every number carries a guaranteed error bound, so the digits it settles are proven and not only computed.</p>

<div class="cards">
 <div class="card"><b>{n:,}</b><span>test points in {s['forms']:,} forms (site release {esc(s.get('site_release'))})</span></div>
 <div class="card good"><b>{fl['points_proven']:,}</b><span>points with a proven value ({pct(fl['points_proven'])})</span></div>
 {cards}
 <div class="card bad"><b>{len(by_form):,}</b><span>forms with a printed digit proven wrong ({fl['points_proven_wrong_in_a_printed_digit']:,} points)</span></div>
 <div class="card"><b>{fl['points_not_proven']:,}</b><span>points with no proof ({pct(fl['points_not_proven'])})</span></div>
</div>

<div class="box">{decides}</div>

<h2>How many printed digits are proven correct</h2>
<div class="two">
 {histograms}
</div>
<p class="dim">A digit counts as proven correct when the printed value is within half a unit of that digit of every number in the proven
enclosure. A printed value with fewer than 30 digits is taken as its 30-digit form (the site strips trailing zeros).</p>

<h2>Printed digits proven wrong ({len(by_form)} forms)</h2>
<p>{wrong_intro} The worst point of each form is shown.</p>
<div class="scroll"><table><tr><th>Record</th><th class="n">Points wrong</th><th class="n">Correct to at most (digits)</th><th>Printed against proven</th></tr>
{''.join(wrong_rows) or '<tr><td colspan=4>None.</td></tr>'}</table></div>
<p class="dim">{wrong_note}</p>

<h2>{unsupported_title} ({len(unsupported_by_form)} forms)</h2>
<p>{unsupported_intro}</p>
<div class="scroll"><table><tr><th>Record</th><th class="n">Points</th><th class="n">Integral known to (digits)</th><th>Example</th></tr>
{''.join(unsupported_rows) or '<tr><td colspan=4>None.</td></tr>'}</table></div>

<h2>Not proven, and a second computation differs ({len(differs_by_form)} forms)</h2>
<p>Of the {fl['points_not_proven']:,} points with no proof, the second computation agrees with the printed value to 29 or 30 digits
at {recomputed.get('agrees with the printed value to 29 or 30 digits', 0):,}, differs at {recomputed.get('differs from the printed value', 0):,}, and could not be
made in the time allowed at {recomputed.get('could not be recomputed', 0):,}. {differs_note}</p>
<div class="scroll"><table><tr><th>Record</th><th class="n">Points</th><th class="n">Digits agreeing</th><th>Printed against mpmath at 40 digits</th><th>Why no proof</th></tr>
{''.join(differ_rows) or '<tr><td colspan=5>None.</td></tr>'}</table></div>

<h2>Test points with a count that is not a whole number ({len(counts)} forms)</h2>
<p>These forms sum over a count (a number of slits, of layers, of terms), and some of their test points give the count as a number
with a fraction, such as 4.67. The sum has no value there; mpmath silently cuts the count down to a whole number, which is what the
printed value reflects. The test points should use whole counts.</p>
<p class="dim">{esc(', '.join(counts)) or 'None.'}</p>

<h2>What could not be proven, and why</h2>
<div class="two">
 {why_columns}
</div>
<p><b>Forms with at least one point not proven ({len(unproven)})</b></p>
<div class="scroll"><table><tr><th>Why</th><th class="n">Forms</th><th>Examples</th></tr>{unproven_rows}</table></div>
<p class="dim">A form that cannot be proven here is still computed by the ordinary calculator and labelled "computed, not proven".
What is proven: arithmetic, elementary and special functions, integrals over a finite range (Arb's rigorous integrator), finite
sums and root searches. What is not yet: infinite sums, integrals over an infinite range, and integrands with a singular point
on the path.</p>

<h2>How this was made</h2>
<p>Data: Stoodfast site release {esc(s.get('site_release'))} (catalogue sha256 <code>{esc((s.get('catalogue_sha256') or '')[:16])}&hellip;</code>).
Engine: {esc(s.get('engine'))}, proving {s.get('digits_proved')} digits at each point, with at most {s.get('time_limit_seconds'):g} seconds a
point and reading. Finished {esc(s.get('finished'))}. To reproduce, in the stoodfast-connect repository:</p>
<p><code>pip install -e "python[mpmath,arb]"</code><br><code>python scripts/prove_test_values.py --out &lt;folder&gt;</code></p>
<p>Every number above is in <code>test-values.json</code> beside this page: every point under both readings with its proven
enclosure, every printed value found wrong, and the reason wherever there is no proof.</p>
</main></body></html>
"""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True, help="folder for test-values.jsonl (resume file), test-values.json and the report")
    ap.add_argument("--digits", type=int, default=PRINTED + 8, help="digits to prove at each point (default 38)")
    ap.add_argument("--time-limit", type=float, default=30.0, help="seconds allowed for one point under one reading")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--only", default="", help="comma-separated record ids")
    ap.add_argument("--give-up-after", type=int, default=3,
                    help="stop trying a form's later points after this many in a row ran out of time (0: never)")
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--no-cross-check", action="store_true",
                    help="skip the second pass (points with no proof, recomputed with mpmath at 40 digits)")
    ap.add_argument("--cross-check-time-limit", type=float, default=30.0)
    args = ap.parse_args()
    os.environ["STOODFAST_MODE"] = "offline"
    from stoodfast import Library, proven
    if not proven.available():
        print("python-flint is not installed: pip install 'stoodfast[arb]'", file=sys.stderr)
        return 2
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    resume = out / "test-values.jsonl"
    lib = Library(mode="offline")
    info = lib.info()
    ids = sorted(lib._catalog()[0])
    if args.only:
        ids = [i for i in ids if i in set(args.only.split(","))]
    done = {}
    if resume.exists():
        for line in resume.read_text().splitlines():
            try:
                row = json.loads(line)
                done[row["id"]] = row
            except (ValueError, KeyError):
                continue                                          # a line cut short by a stop: computed again
    todo = [i for i in ids if i not in done]
    if todo and not args.report_only:
        print(f"{len(todo)} records to prove ({len(done)} already in {resume.name}), {args.jobs} at a time", flush=True)
        started = time.time()
        with multiprocessing.Pool(args.jobs, maxtasksperchild=40) as pool, resume.open("a") as f:
            jobs = [(i, args.digits, args.time_limit, args.give_up_after) for i in todo]
            for k, row in enumerate(pool.imap_unordered(one, jobs, chunksize=1), 1):
                f.write(json.dumps(row, separators=(",", ":")) + "\n")
                f.flush()
                done[row["id"]] = row
                if k % 50 == 0 or k == len(todo):
                    print(f"  {k}/{len(todo)} records, {time.time() - started:.0f} s", flush=True)
    results = [done[i] for i in ids if i in done]
    # Second pass: the points with no proof, by mpmath at 40 digits (evidence, not proof).
    second = out / "test-values-mpmath.jsonl"
    checked = {}
    if second.exists():
        for line in second.read_text().splitlines():
            try:
                row = json.loads(line)
                checked[row["id"]] = row
            except (ValueError, KeyError):
                continue
    if not args.no_cross_check and not args.report_only:
        jobs = []
        for r in results:
            points = {form: [row["point"] for row in body["points"] if row.get("as_float64", row["as_decimals"]).get("proven") is None]
                      for form, body in r.get("forms", {}).items()}
            points = {form: ks for form, ks in points.items() if ks}
            if points and r["id"] not in checked:
                jobs.append((r["id"], points, args.cross_check_time_limit))
        if jobs:
            print(f"{len(jobs)} records have points with no proof: recomputing those with mpmath at 40 digits", flush=True)
            with multiprocessing.Pool(args.jobs, maxtasksperchild=40) as pool, second.open("a") as f:
                for k, row in enumerate(pool.imap_unordered(cross_check, jobs, chunksize=1), 1):
                    f.write(json.dumps(row, separators=(",", ":")) + "\n")
                    f.flush()
                    checked[row["id"]] = row
                    if k % 25 == 0 or k == len(jobs):
                        print(f"  {k}/{len(jobs)} records", flush=True)
    meta = {"site_release": (info.get("snapshot") or {}).get("site_release"),
            "catalogue_sha256": (info.get("catalogue") or {}).get("sha256"),
            "engine": proven.engine(), "digits_proved": args.digits, "time_limit_seconds": args.time_limit,
            "records_read": len(results), "records_in_library": len(ids),
            "finished": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "complete": len(results) == len(ids)}
    doc = summarise(results, meta, checked)
    doc["points"] = {r["id"]: r.get("forms", {}) for r in results}
    (out / "test-values.json").write_text(json.dumps(doc, indent=0, separators=(",", ":")))
    (out / "test-values-report.html").write_text(report(doc))
    print(json.dumps(doc["summary"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
