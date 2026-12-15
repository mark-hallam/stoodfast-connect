#!/usr/bin/env python3
"""Evaluate every pure form in the library through the whitelist evaluator and
compare with the record's own test values. Prints a JSON summary.

    python scripts/check_corpus.py [--digits 15] [--time-limit 20] [--jobs 8] [--backend auto|float64]

A form counts as reproduced only when the self-check against the record's test
values passes. This is the measure quoted in the README.

    python scripts/check_corpus.py --backend float64 --all-points
        Every test point of every form through the float64 evaluator: at how many points a value is returned,
        why it is refused at the others, and whether every value returned agrees with the record to the digits shown.

    python scripts/check_corpus.py --printed-inputs [--details FILE]
        The record's test values against the record's own inputs, read two ways at 40 digits: as the decimals
        printed, and as the float64 values those decimals stand for. Lists every point where the value printed is
        not reproduced to the digits printed.
"""
from __future__ import annotations

import argparse
import collections
import json
import multiprocessing
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python" / "src"))


def one(job):
    fid, digits, limit, backend = job
    from stoodfast import Library, StoodfastError
    global _LIB
    try:
        lib = _LIB
    except NameError:
        lib = _LIB = Library(mode="offline")
    out = []
    try:
        record, _ = lib._record(fid)
    except StoodfastError as e:
        return [(fid, "record", e.code, e.message[:120])]
    pure = record.get("pure") or {}
    for form, part in (("exact", "exact_definition"), ("most_exact", "most_exact_formula")):
        p = pure.get(part)
        if not isinstance(p, dict) or not isinstance((p.get("python") or {}).get("target"), str):
            continue
        tests = p.get("test_values") or []
        if not tests:
            out.append((fid, form, "no_test_values", ""))
            continue
        try:
            data, _c = lib.evaluate_formula(fid, dict(tests[0]["at"]), form=form, digits=digits, time_limit=limit,
                                            backend=backend)
            sc = data["self_check"]
            out.append((fid, form, "ok" if sc.get("passed") else "unchecked", str(sc.get("max_relative_difference"))))
        except StoodfastError as e:
            out.append((fid, form, e.code, e.message[:160]))
    return out


def every_point(job):
    """Every test point of one formula's forms through the evaluator named (float64 in practice)."""
    fid, digits, limit, backend = job
    from stoodfast import Library, StoodfastError
    global _LIB
    try:
        lib = _LIB
    except NameError:
        lib = _LIB = Library(mode="offline")
    out = []
    try:
        record, _ = lib._record(fid)
    except StoodfastError:
        return out
    for form, part in (("exact", "exact_definition"), ("most_exact", "most_exact_formula")):
        p = (record.get("pure") or {}).get(part)
        if not isinstance(p, dict) or not isinstance((p.get("python") or {}).get("target"), str) or not p.get("test_values"):
            continue
        rows = []
        for k, t in enumerate(p["test_values"]):
            try:
                data, _c = lib.evaluate_formula(fid, dict(t["at"]), form=form, digits=digits, time_limit=limit, backend=backend)
                try:
                    want, got = float(t["value"]), float(data["value"])
                    diff = abs(got - want) / max(abs(want), abs(got), 5e-324)
                    agrees = diff <= 10.0 ** -(data["digits"] - 1)
                except (ValueError, OverflowError):
                    agrees = False
                rows.append(("ok", data["digits"], agrees, data["self_check"].get("complete") is False, k, data["value"], str(t["value"])[:44]))
            except StoodfastError as e:
                reason = (e.details.get("reason") or ("a function double precision lacks here" if "mp." in e.message else "self-check out of range")
                          if e.code == "needs_mpmath" else "does not reproduce the test values" if e.code == "refused" else e.code)
                rows.append(("refused", reason, k))
        out.append((fid, form, rows))
    return out


def printed_inputs(job):
    """Each test value against the record's own inputs read as decimals, and read as float64 values. Digits agreeing.
    Test values of version 2 belong to the decimals printed: they are read that way only."""
    fid, limit = job
    import mpmath
    from stoodfast import Library, StoodfastError
    from stoodfast.safe_eval import exact_points
    global _LIB
    try:
        lib = _LIB
    except NameError:
        lib = _LIB = Library(mode="offline")
    mp = mpmath.mp.clone()
    mp.dps = 60
    out = []
    try:
        record, _ = lib._record(fid)
    except StoodfastError:
        return out

    def digits_agreeing(text, want):
        try:
            a, b = mp.mpf(text), mp.mpf(want)
        except (ValueError, TypeError):
            return None                                           # a complex value, or text that is not a number
        if a == b:
            return 99
        scale = max(abs(a), abs(b))
        return int(mp.floor(-mp.log10(abs(a - b) / scale)))
    for form, part in (("exact", "exact_definition"), ("most_exact", "most_exact_formula")):
        p = (record.get("pure") or {}).get(part)
        if not isinstance(p, dict) or not isinstance((p.get("python") or {}).get("target"), str) or not p.get("test_values"):
            continue
        for k, t in enumerate(p["test_values"]):
            row = {"id": fid, "form": form, "point": k, "printed": str(t.get("value"))[:60]}
            if isinstance(t.get("digits"), int):
                row["stated"] = t["digits"]
            for name, binary in (("as_decimals", False), ("as_float64", True))[:1 if exact_points(p) else 2]:
                try:
                    data, _c = lib.evaluate_formula(fid, dict(t["at"]), form=form, digits=40, time_limit=limit, backend="mpmath",
                                                    _unchecked=True, _as_test_point=binary)
                    row[name] = digits_agreeing(data["value"], t.get("value"))
                    row[name + "_value"] = data["value"][:48]
                except StoodfastError as e:
                    row[name] = e.code
            out.append(row)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--digits", type=int, default=15)
    ap.add_argument("--time-limit", type=float, default=20.0)
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--backend", default="auto")
    ap.add_argument("--details", default=None, help="write per-form outcomes to this JSON file")
    ap.add_argument("--all-points", action="store_true", help="every test point of every form (use with --backend float64)")
    ap.add_argument("--printed-inputs", action="store_true", help="test values against the inputs as printed and as float64 values")
    args = ap.parse_args()
    os.environ["STOODFAST_MODE"] = "offline"
    from stoodfast import Library
    ids = sorted(Library(mode="offline")._catalog()[0])
    if args.printed_inputs:
        with multiprocessing.Pool(args.jobs) as pool:
            rows = [r for chunk in pool.imap_unordered(printed_inputs, [(i, args.time_limit) for i in ids], chunksize=2) for r in chunk]
        printed = lambda r: r["stated"] if "stated" in r else len(re.split(r"[eE]", r["printed"])[0].lstrip("+-").replace(".", "").lstrip("0"))     # digits printed
        belongs = lambda r: "as_float64" if "as_float64" in r else "as_decimals"          # the reading the values belong to
        short = lambda r, key: isinstance(r.get(key), int) and r[key] < min(printed(r), 30) - 1
        summary = {"mode": "test values against the record's own inputs, at 40 digits", "points": len(rows),
                   "points_read_as_decimals_only": sum(1 for r in rows if "as_float64" not in r),
                   "not_reproduced_as_float64_values": sum(1 for r in rows if short(r, "as_float64")),
                   "not_reproduced_as_decimals_printed": sum(1 for r in rows if short(r, "as_decimals")),
                   "could_not_be_computed": sum(1 for r in rows if not isinstance(r[belongs(r)], int)),
                   "digits_agreeing_as_decimals_printed": dict(sorted(collections.Counter(
                       ("under 6" if r["as_decimals"] < 6 else "6 to 11" if r["as_decimals"] < 12 else "12 to 15" if r["as_decimals"] < 16
                        else "16 to 19" if r["as_decimals"] < 20 else "20 to 28" if r["as_decimals"] < 29 else "all printed")
                       for r in rows if isinstance(r["as_decimals"], int)).items()))}
        if args.details:
            Path(args.details).write_text(json.dumps(sorted(rows, key=lambda r: (r["id"], r["form"], r["point"])), indent=0))
        print(json.dumps(summary, indent=1))
        return 0
    jobs = [(i, args.digits, args.time_limit, args.backend) for i in ids]
    if args.all_points:
        with multiprocessing.Pool(args.jobs) as pool:
            forms = [r for chunk in pool.imap_unordered(every_point, jobs, chunksize=4) for r in chunk]
        reasons, by_reason, shown, wrong = collections.Counter(), collections.defaultdict(list), collections.Counter(), []
        points = answered = partial = 0
        every = some = none = 0
        for fid, form, rows in sorted(forms):
            good = [r for r in rows if r[0] == "ok"]
            points += len(rows)
            answered += len(good)
            every, some, none = every + (len(good) == len(rows)), some + (0 < len(good) < len(rows)), none + (not good)
            for r in good:
                shown[r[1]] += 1
                partial += r[3]
                if not r[2]:
                    wrong.append({"id": fid, "form": form, "point": r[4], "shown": r[5], "digits": r[1], "record": r[6]})
            for reason in {r[1] for r in rows if r[0] == "refused"}:
                by_reason[reason].append(f"{fid}/{form}")
            reasons.update(r[1] for r in rows if r[0] == "refused")
        summary = {"mode": "every test point", "backend": args.backend, "forms": len(forms), "points": points, "points_answered": answered,
                   "forms_answered_at_every_point": every, "forms_refused_at_some_points": some, "forms_refused_at_every_point": none,
                   "refused_points_by_reason": dict(reasons.most_common()),
                   "forms_refused_somewhere_by_reason": {k: len(v) for k, v in by_reason.items()},
                   "forms_refused_for_range_or_precision": {k: v for k, v in by_reason.items() if re.search("flow|number|precision|range", k)},
                   "digits_shown": dict(sorted(shown.items())), "answers_with_a_partial_self_check": partial,
                   "values_that_disagree_with_the_record_at_the_digits_shown": len(wrong), "disagreements": wrong[:40]}
        if args.details:
            Path(args.details).write_text(json.dumps(sorted(forms), indent=0))
        print(json.dumps(summary, indent=1))
        return 0
    with multiprocessing.Pool(args.jobs) as pool:
        rows = [r for chunk in pool.imap_unordered(one, jobs, chunksize=4) for r in chunk]
    counts = collections.Counter(r[2] for r in rows)
    summary = {"formulas": len(ids), "forms": len(rows), "outcomes": dict(counts.most_common()),
               "reproduced_share": round(counts["ok"] / max(1, len(rows)), 4),
               "digits": args.digits, "time_limit": args.time_limit, "backend": args.backend}
    if args.details:
        Path(args.details).write_text(json.dumps(sorted(rows), indent=0))
    print(json.dumps(summary, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
