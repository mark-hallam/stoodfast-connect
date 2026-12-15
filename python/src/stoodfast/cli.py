"""Command line: ``stoodfast search|get|eval|accuracy|cite|claims|related|update|info|mcp``.

A thin adapter over the action layer. ``--json`` prints the same envelope the
MCP server and the libraries return. Exit status: 0 success, 1 the action
failed (not found, refused, ...), 2 bad usage.
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Optional

from . import __connector_version__, __version__, spec
from .actions import Library
from .errors import StoodfastError
from .store import Store


class _Version(argparse.Action):
    """Print the version on one line (argparse's own version action wraps a long line at the terminal width)."""

    def __call__(self, parser, namespace, values, option_string=None):
        print(version_line())
        parser.exit()


def version_line() -> str:
    """The package version and the site release its bundled snapshot was taken from."""
    from .store import snapshot_release
    release = snapshot_release()
    return (f"stoodfast {__version__} (connector code {__connector_version__}; "
            + (f"library copy: site release {release})" if release else "no bundled copy of the library)"))


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", help="print the full machine-readable result")
    net = common.add_mutually_exclusive_group()
    net.add_argument("--live", action="store_true", help="read from stoodfast.com first (default: local data first)")
    net.add_argument("--offline", action="store_true", help="never use the network")

    ap = argparse.ArgumentParser(prog="stoodfast", description="Stoodfast: verified science formulas in exact form, with stated accuracy.")
    ap.add_argument("--version", action=_Version, nargs=0, help="show the version and exit")
    sub = ap.add_subparsers(dest="command", metavar="command")

    p = sub.add_parser("search", parents=[common], help="find formulas by name, alias, symbol, quantity, field or free text")
    p.add_argument("query", nargs="*")
    p.add_argument("--field")
    p.add_argument("--symbol")
    p.add_argument("--quantity")
    p.add_argument("--status", choices=["proven", "measured", "exact", "machine-checked", "reported"])
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--offset", type=int, default=0)

    p = sub.add_parser("get", parents=[common], help="one formula record")
    p.add_argument("id")
    p.add_argument("--full", action="store_true", help="the whole record")
    p.add_argument("--forms", help="comma-separated: text,latex,mathml,python")

    p = sub.add_parser("eval", parents=[common], help="compute a formula: stoodfast eval hall-factor S=0.0001")
    p.add_argument("id")
    p.add_argument("inputs", nargs="*", metavar="name=value")
    p.add_argument("--form", choices=["auto", "exact", "most_exact"], default="auto")
    p.add_argument("--digits", type=int, default=30)
    p.add_argument("--proven", action="store_true",
                   help="a value only when its digits are proven by ball arithmetic (pip install 'stoodfast[arb]'); "
                        "without this flag the digits are proven where possible and computed otherwise, and the output says which")
    p.add_argument("--time-limit", type=float, default=None, help="seconds allowed (default 20)")

    p = sub.add_parser("accuracy", parents=[common], help="status (proven, measured, exact as written, ...), value, range, evidence")
    p.add_argument("id")

    p = sub.add_parser("cite", parents=[common], help="BibTeX, plain text and CSL-JSON")
    p.add_argument("id")
    p.add_argument("--style", choices=["all", "bibtex", "plain", "csl"], default="all")

    p = sub.add_parser("claims", parents=[common], help="audited accuracy claims of published everyday formulas")
    p.add_argument("id", nargs="?")
    p.add_argument("--query")
    p.add_argument("--full", action="store_true")

    p = sub.add_parser("related", parents=[common], help="neighbours in the relationship graph")
    p.add_argument("id")
    p.add_argument("--type")
    p.add_argument("--limit", type=int, default=25)

    p = sub.add_parser("update", parents=[common], help="refresh the local copy from stoodfast.com")
    p.add_argument("--quick", action="store_true", help="indexes only; records are fetched when first asked for")

    sub.add_parser("info", parents=[common], help="state: mode, snapshot and cache dates, counts, licence")
    sub.add_parser("mcp", help="run the MCP server on stdio (same as stoodfast-mcp)")
    return ap


def failed_files_text(summary: dict, limit: int = 40) -> str:
    """The files an update could not download, by name, each with the reason (after three more tries each)."""
    names = summary.get("failed") or []
    why = summary.get("failed_why") or {}
    lines = [f"{len(names)} file{'s' if len(names) != 1 else ''} failed to download (each was tried "
             f"{1 + 3} times):"]
    lines += [f"  {n}" + (f": {why[n]}" if why.get(n) else "") for n in names[:limit]]
    if len(names) > limit:
        lines.append(f"  ... and {len(names) - limit} more (stoodfast update --json lists them all)")
    return "\n".join(lines)


def _arguments(ns) -> tuple:
    c = ns.command
    if c == "search":
        return "search_formulas", {"query": " ".join(ns.query), "field": ns.field, "symbol": ns.symbol,
                                   "quantity": ns.quantity, "status": ns.status, "limit": ns.limit, "offset": ns.offset}
    if c == "get":
        return "get_formula", {"id": ns.id, "detail": "full" if ns.full else "summary",
                               "forms": ns.forms.split(",") if ns.forms else None}
    if c == "eval":
        inputs = {}
        for item in ns.inputs:
            name, sep, value = item.partition("=")
            if not sep or not name or not value:
                raise SystemExit(f"stoodfast eval: expected name=value, got {item[:60]!r}")
            inputs[name] = value
        return "evaluate_formula", {"id": ns.id, "inputs": inputs, "form": ns.form, "digits": ns.digits,
                                    "proven": bool(ns.proven)}
    if c == "accuracy":
        return "get_accuracy", {"id": ns.id}
    if c == "cite":
        return "cite_formula", {"id": ns.id, "style": ns.style}
    if c == "claims":
        return "get_claims", {"id": ns.id, "query": ns.query, "detail": "full" if ns.full else "summary"}
    if c == "related":
        return "related_formulas", {"id": ns.id, "type": ns.type, "limit": ns.limit}
    raise SystemExit(2)


def _cite_line(cit: dict) -> str:
    bits = [cit.get("url") or "", f"retrieved {cit.get('retrieved')} ({cit.get('origin')})"]
    if cit.get("fingerprint"):
        bits.append(f"fingerprint {cit['fingerprint']}")
    bits.append(f"{cit.get('license')}, {cit.get('attribution')}")
    return "Source: " + "; ".join(b for b in bits if b)


def _human(action: str, data: dict) -> str:
    out = []
    if action == "search_formulas":
        for h in data["results"]:
            acc = h["accuracy"]
            label = acc.get("status_label") or acc["status"]
            out.append(f"{h['id']}\n    {h['title']}  [{label}" + (f": {acc['text']}" if acc.get("text") and acc["text"] != label else "") + "]"
                       f"\n    {h.get('computes') or ''}")
        out.append(f"{data['count']} of {data['total']} matches" + (f". {data['note']}" if data.get("note") else "")
                   + (f" (more: --offset {data['next_offset']})" if data.get("more") else ""))
        if data.get("unmatched_words"):
            out.append("Words that match nothing in the library: " + ", ".join(data["unmatched_words"]))
        for n in data.get("near_matches") or []:              # never results: each lacks at least one word of the query
            out.append(f"  near match (not a result): {n['id']}: {n.get('title')}  [lacks: {', '.join(n['missing_words'])}]")
    elif action == "get_formula":
        if "record" in data:
            return json.dumps(data["record"], indent=1, ensure_ascii=False)
        out.append(f"{data['title']}  ({data['id']})")
        out.append(f"Computes: {data.get('computes')}")
        ed = data.get("exact_definition") or {}
        out.append(f"Exact definition: {ed.get('text')}")
        pure = ed.get("pure") or {}
        for name, info in (pure.get("symbols") or {}).items():
            rng = f", range {info['range']}" if info.get("range") else ""
            out.append(f"    {name}: {info.get('meaning')} [{info.get('unit')}]{rng}")
        mef = data.get("most_exact_formula")
        if mef:
            out.append(f"Most exact formula: {mef.get('name')}\n    {mef.get('expression')}")
        out.append(f"Accuracy: {data['accuracy']['quote']}")
        out.append(f"Page: {(data.get('urls') or {}).get('page')}")
    elif action == "evaluate_formula":
        t = data.get("target") or {}
        out.append(f"{t.get('name') or 'value'} = {data['value']}" + (f" [{data['unit']}]" if data.get("unit") else ""))
        if data.get("certainty") == "proven digits":
            enc = data["enclosure"]
            out.append(f"Proven digits: all {data['digits']} shown. The true value lies between\n    {enc['lower']}\n    {enc['upper']}")
        elif data.get("certainty"):
            out.append(f"Computed, not proven: {data['digits']} digits shown"
                       + (f" (no proof here: {data['not_proven_because']})" if data.get("not_proven_because") else "")
                       + (f" ({data['proven_digits_hint']})" if data.get("proven_digits_hint") else ""))
        for name, read in (data.get("inputs_read") or {}).items():
            if read["read_as"] != "exact decimal":
                out.append(f"Input {name} = {read['given']} read as the {read['read_as']}: {read['value']}")
        out.append(f"Form: {data['form'].replace('_', ' ')}" + (f" ({data['form_name']})" if data.get("form_name") else ""))
        out.append(f"Accuracy of the form: {data['accuracy']['quote']}")
        if data.get("solved_parameter"):
            sp = data["solved_parameter"]
            out.append(f"Solved {sp['name']} = {sp['value']}")
        if data.get("constants"):
            out.append("Constants: " + ", ".join(f"{k} = {v}" for k, v in data["constants"].items()))
        sc = data["self_check"]
        if sc.get("passed"):
            out.append(f"Self-check: {'agrees with' if data.get('certainty') == 'proven digits' else 'reproduces'} "
                       f"{sc['points']} of the record's {sc['of']} test values "
                       f"(largest relative difference {sc['max_relative_difference']})")
        for w in data.get("warnings") or []:
            out.append(f"Warning: {w}")
    elif action == "get_accuracy":
        out.append(f"{data['title']}  ({data['id']})")
        out.append(f"Status: {data['status_label']}")
        out.append(f"Quote: {data['quote']}")
        out.append(f"Meaning: {data['status_meaning']}")
        if data.get("method"):
            out.append(f"Method: {data['method']}")
        if data.get("evidence_url"):
            out.append(f"Evidence: {data['evidence_url']}")
        for c in data.get("audited_claims") or []:
            out.append(f"Audited everyday formula: {c['id']}: {c.get('name') or c.get('formula')}")
    elif action == "cite_formula":
        for k in ("plain", "bibtex"):
            if k in data:
                out.append(data[k])
                out.append("")
        if "csl" in data and "plain" not in data:
            out.append(json.dumps(data["csl"], indent=1, ensure_ascii=False))
        for s in data.get("primary_sources") or []:
            out.append(f"Primary source ({s['role']}): {s['text']}")
    elif action == "get_claims":
        def one_line(c):
            first = (c.get("results") or [{}])[0] if isinstance(c.get("results"), list) and c.get("results") else {}
            worst = c.get("proven_worst_error") if "proven_worst_error" in c else first.get("proven_worst_error")
            if isinstance(worst, dict):                   # the site's own text: a percent for relative, never for absolute
                worst = worst.get("text") if worst.get("error_kind") == "absolute" else worst.get("percent_text")
            label = c.get("label") or c.get("verdict") or first.get("verdict")
            bits = [f"proven worst error {worst}" if worst else None, f"label: {label}" if label else None]
            return f"{c['id']}: {c.get('name') or c.get('formula')}\n    " + "; ".join(b for b in bits if b)
        if data["kind"] == "claim":
            c, r = data["claim"], data["summary"]
            out.append(f"{r['id']}: {r.get('name')}")
            if c.get("formula"):
                out.append(f"Formula: {c['formula']}")
            if r.get("proven_worst_error_text"):
                out.append(f"Proven worst error: {r['proven_worst_error_text']}"
                           + (f" ({r['error_kind']} error)" if r.get("error_kind") and "absolute" not in r["proven_worst_error_text"] else "")
                           + (f" on {r['range']}" if r.get("range") else ""))
            if r.get("certified_value"):
                out.append(f"Certified value: {r['certified_value']}")
            if r.get("label"):
                out.append(f"Label: {r['label']}  (rule: {r.get('label_rule')})")
            for v in c.get("verdicts") or []:
                out.append(f"    {v.get('claim')}: {v.get('verdict')}")
            out.append(f"Verdict: {r.get('verdict')}")
            if isinstance(r.get("source_check"), dict):
                sc = r["source_check"]
                out.append(f"Source check: {sc.get('status')}" + (f" ({sc['class']})" if sc.get("class") else ""))
            if r.get("citation"):
                out.append(f"Citation: {r['citation']}")
            if data.get("library_formula"):
                out.append(f"Audited against: {data['library_formula']['id']}")
        else:
            for c in data["claims"]:
                out.append(one_line(c))
            out.append(f"{data['count']} audited claims" + (f". {data['note']}" if data.get("note") else ""))
            if data.get("unmatched_words"):
                out.append("Words that match no audit: " + ", ".join(data["unmatched_words"]))
            for n in data.get("near_matches") or []:          # never results: each lacks at least one word of the query
                out.append(f"  near match (not a result): {n['id']}: {n.get('name')}  [lacks: {', '.join(n['missing_words'])}]")
    elif action == "related_formulas":
        for r in data["related"]:
            arrow = "->" if r.get("direction") == "out" else "<-"
            out.append(f"{arrow} {r['type']}: {r['id']}  ({r.get('title')})" + (f"\n    {r['note']}" if r.get("note") else ""))
        out.append(f"{len(data['related'])} of {data['total']} related")
    return "\n".join(out)


def main(argv: Optional[list] = None) -> int:
    ap = _parser()
    ns = ap.parse_args(argv)
    if not ns.command:
        ap.print_help()
        return 2
    if ns.command == "mcp":
        from .mcp_server import main as mcp_main
        return mcp_main()
    mode = "live" if getattr(ns, "live", False) else "offline" if getattr(ns, "offline", False) else None
    try:
        lib = Library(Store(mode=mode))
        if ns.command == "update":
            summary = lib.store.update(records=not ns.quick, progress=None if ns.json else lambda m: print(m, file=sys.stderr))
            print(json.dumps(summary, indent=1) if ns.json else
                  f"Updated: {summary['formulas']} formulas, {summary['changed']} files changed, "
                  f"{summary['unchanged']} unchanged, {summary['failed_count']} failed, in {summary['seconds']} s "
                  f"({summary['cache_dir']})")
            if summary["failed_count"] and not ns.json:
                print(failed_files_text(summary), file=sys.stderr)
            return 1 if summary["failed_count"] else 0
        if ns.command == "info":
            state = lib.info()
            if ns.json:
                print(json.dumps(state, indent=1))
            else:
                snap = state.get("snapshot") or {}
                print(f"Stoodfast {__version__} (connector code {__connector_version__}): {state.get('formulas')} formulas, "
                      f"mode {state['mode']}\n"
                      f"Bundled copy of the library: site release {snap.get('site_release')}, retrieved "
                      f"{str(snap.get('retrieved') or '')[:10]}\n"
                      f"Cache: {state['cache']['files']} files, updated {state['cache'].get('updated')}\n"
                      f"Data licence: {state['license']['data']['spdx']}; attribution: {state['license']['data']['attribution']}")
            return 0
        name, args = _arguments(ns)
        if name == "evaluate_formula" and ns.time_limit:
            lib.eval_time_limit = max(0.1, min(ns.time_limit, 3600.0))
        result = lib.run(name, args)
    except StoodfastError as e:
        result = {"ok": False, "action": ns.command, "error": e.to_dict(), "notice": spec.notice()}
    if ns.json:
        print(json.dumps(result, indent=1, ensure_ascii=False, allow_nan=False))
        return 0 if result["ok"] else 1
    if not result["ok"]:
        err = result["error"]
        print(f"stoodfast: {err['message']}" + (f"\n  {err['hint']}" if err.get("hint") else ""), file=sys.stderr)
        if err.get("details"):
            print("  " + json.dumps(err["details"], ensure_ascii=False)[:1500], file=sys.stderr)
        return 1
    print(_human(result["action"], result["data"]))
    print(_cite_line(result["citation"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
