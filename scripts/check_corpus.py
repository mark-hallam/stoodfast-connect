#!/usr/bin/env python3
"""Evaluate every pure form in the library through the whitelist evaluator and
compare with the record's own test values. Prints a JSON summary.

    python scripts/check_corpus.py [--digits 15] [--time-limit 20] [--jobs 8] [--backend auto|float64]

A form counts as reproduced only when the self-check against the record's test
values passes. This is the measure quoted in the README.
"""
from __future__ import annotations

import argparse
import collections
import json
import multiprocessing
import os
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--digits", type=int, default=15)
    ap.add_argument("--time-limit", type=float, default=20.0)
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--backend", default="auto")
    ap.add_argument("--details", default=None, help="write per-form outcomes to this JSON file")
    args = ap.parse_args()
    os.environ["STOODFAST_MODE"] = "offline"
    from stoodfast import Library
    ids = sorted(Library(mode="offline")._catalog()[0])
    jobs = [(i, args.digits, args.time_limit, args.backend) for i in ids]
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
