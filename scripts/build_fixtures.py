#!/usr/bin/env python3
"""Cut a small copy of the live site for tests: spec/fixtures/site.

Both test suites (pytest and the Node test runner) serve this folder as if it were
stoodfast.com, so the Python and TypeScript implementations are held to the same
data and the same expected answers (spec/conformance.json).

Which files are needed is not guessed: js/scripts/record-fixture-paths.ts runs every
conformance case against the live site with a recording fetch and prints the paths.
Those files are copied byte for byte and checked against the site's manifest.json.
A few large files are cut down to the formulas in the fixture (catalogue, graph,
published-claims.json) or reduced to what a test needs (pure-form files: constants
only); spec/fixtures/README.md says which.

    python scripts/build_fixtures.py          # needs the network and Node 22.18+
"""
from __future__ import annotations

import hashlib
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "spec" / "fixtures" / "site"
sys.path.insert(0, str(ROOT / "python" / "src"))

from stoodfast.store import Store  # noqa: E402

CUT = ("formulas/catalog.json", "formulas/graph.json", "published-claims.json")
PURE = ("hall-factor", "kepler")                     # carry constant_values for e, k_B and G
KEEP_CLAIMS = ("colebrook-swamee-jain", "colebrook-haaland", "voigt-olivero-longbothum", "cooper-jacob")   # in the cut published-claims.json


AS_WRITTEN = ROOT / "spec" / "fixtures" / "exact-as-written"
# records and audits of the coming site release that the second set of tests reads
NEXT_RECORDS = ("ackeret-supersonic-airfoil-lift", "kepler", "haaland-friction-factor", "blackbody", "cooper-jacob-drawdown",
                "thomsen-weak-anisotropy-velocity")
NEXT_OTHER = ("claims/cooper-jacob.json", "formulas/lookup.json")


# Records kept in both shapes of test values, whichever one the live site has: "exact-inputs" (test_values_version 2: the
# inputs are exact decimals, each value says how many digits are known and how) and "float-inputs" (the shape before: the
# inputs are float64 numbers in their shortest form). An ordinary form, special functions, a root search, an infinite sum,
# an integral, values far outside float64, values computed and not proven, Python code that gives few digits, and
# two values whose last digit hangs on the rounding rule.
SHAPE_RECORDS = ("kepler", "hall-factor", "blackbody", "faxen-lamm-sedimentation-boundary", "einstein-relation", "bcs-critical-field",
                 "kepler-equation-orbit-position", "harmonic-oscillator-vibrational-heat-capacity", "debye-heat-capacity",
                 "berg-sorensen-trap-power-spectrum", "colebrook-friction-factor", "spherical-earth-ballistic-range",
                 "gorter-casimir-superfluid-density")


def write_shape(name: str, site: Path) -> int:
    """spec/fixtures/<name>/: those records, byte for byte, from a build folder of the site that has that shape."""
    out = ROOT / "spec" / "fixtures" / name
    files = {f"formulas/{fid}.json": (site / f"formulas/{fid}.json").read_bytes() for fid in SHAPE_RECORDS}
    for path, data in files.items():
        version = json.loads(data)["pure"]["exact_definition"].get("test_values_version")
        if (version == 2) != (name == "exact-inputs"):
            raise SystemExit(f"{path} in {site} has test_values_version {version}: not the shape of {name}")
    if out.exists():
        shutil.rmtree(out)
    for path, data in files.items():
        (out / path).parent.mkdir(parents=True, exist_ok=True)
        (out / path).write_bytes(data)
    print(f"spec/fixtures/{name}: {len(files)} records")
    return 0


def write_as_written(site: Path, next_site: Path) -> int:
    """The files of a build of the site that says "exact as written" (a formula's accuracy status, and every
    accuracy text that was the bare word "exact"), as an overlay on the cut of the live site: the catalogue (cut to
    the same formulas), the title and field lists, and a few records and audits. Taken byte for byte from that
    build, so both wordings are tested against real files. Once the live site carries the wording, the cut itself
    does, and this overlay is only the difference that is left."""
    if AS_WRITTEN.exists():
        shutil.rmtree(AS_WRITTEN)
    written = 0

    def put(path: str, data: bytes) -> None:
        nonlocal written
        target = AS_WRITTEN / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        written += 1
    keep = set(json.loads((site / "formulas/catalog.json").read_text(encoding="utf-8"))["formulas"]) | set(NEXT_RECORDS)
    catalog = json.loads((next_site / "formulas/catalog.json").read_text(encoding="utf-8"))
    catalog["formulas"] = {k: v for k, v in catalog["formulas"].items() if k in keep}
    put("formulas/catalog.json", (json.dumps(catalog, ensure_ascii=False, indent=1) + "\n").encode("utf-8"))
    for folder in ("alpha", "fields"):
        for file in sorted((site / "formulas" / folder).glob("*.json")):
            fresh = next_site / "formulas" / folder / file.name
            if fresh.is_file() and fresh.read_bytes() != file.read_bytes():
                put(f"formulas/{folder}/{file.name}", fresh.read_bytes())
    for path in [f"formulas/{fid}.json" for fid in NEXT_RECORDS] + list(NEXT_OTHER):
        put(path, (next_site / path).read_bytes())
    return written


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--next-site", help="a build folder of the site's coming release: rewrites spec/fixtures/exact-as-written from it")
    ap.add_argument("--exact-inputs-site", help="a build folder of the site with test_values_version 2: rewrites spec/fixtures/exact-inputs from it, and nothing else")
    ap.add_argument("--float-inputs-site", help="a build folder of the site before that: rewrites spec/fixtures/float-inputs from it, and nothing else")
    args = ap.parse_args()
    for name, folder in (("exact-inputs", args.exact_inputs_site), ("float-inputs", args.float_inputs_site)):
        if folder:
            return write_shape(name, Path(folder))
    next_site = args.next_site
    recorded = json.loads(subprocess.run(["node", str(ROOT / "js/scripts/record-fixture-paths.ts")], check=True,
                                         capture_output=True, text=True, cwd=ROOT / "js").stdout)
    store = Store(mode="live", cache_dir=tempfile.mkdtemp(prefix="stoodfast-fixtures-"), snapshot=None)
    manifest = store.read_json("manifest.json")[0]
    hashes = {p: v["sha256"] for p, v in manifest["files"].items()}
    # The claims index and the audit word index, each with whatever parts it lists, and every audit
    # the index names: the fixture site is whole as far as audits go, so a test can walk them all.
    split = set()
    for path in ("claims/index.json", "claims/words.json"):
        split.add(path)
        main = store.read_json(path)[0]
        folder, stem = path.rsplit("/", 1)[0], path.rsplit("/", 1)[1][:-len(".json")]
        holders = [main]
        for part in main.get("parts") or []:
            name = str(part.get("url", "")).rsplit("/", 1)[-1]
            if name.startswith(stem + ".") and name.endswith(".json"):
                split.add(f"{folder}/{name}")
                holders.append(store.read_json(f"{folder}/{name}")[0])
        if path == "claims/index.json":
            for holder in holders:
                split.update(f"claims/{c}.json" for c in (holder.get("claims") or {}))
    wanted = sorted(set(recorded["found"]) | split
                    | {"formulas/aliases.json", "formulas/lookup.json", "llms.txt", "stoodfast.json"})
    # Built beside the old cut and swapped in only when complete: a run that stops half way (the site mid-publish,
    # a file that does not match the manifest) leaves the fixtures as they were.
    global OUT
    final, OUT = OUT, OUT.with_name("site.building")
    if OUT.exists():
        shutil.rmtree(OUT)

    def put(path: str, data: bytes):
        target = OUT / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def dump(obj) -> bytes:
        return (json.dumps(obj, indent=1, ensure_ascii=False) + "\n").encode("utf-8")

    verbatim, unverified = [], []
    for path in wanted:
        if path in CUT or path.startswith("formulas/pure/") or path == "manifest.json":
            continue
        doc = store.read(path)
        if path in hashes and path != "stoodfast.json":
            if hashlib.sha256(doc.data).hexdigest() != hashes[path]:
                print(f"{path} does not match the site's manifest; the site may be mid-build: run again", file=sys.stderr)
                return 1
        else:
            unverified.append(path)
        put(path, doc.data)
        verbatim.append(path)

    ids = sorted(p[len("formulas/"):-len(".json")] for p in verbatim if p.count("/") == 1 and p.startswith("formulas/")
                 and p not in ("formulas/aliases.json", "formulas/lookup.json"))
    keep = set(ids)
    catalog = store.read_json("formulas/catalog.json")[0]
    catalog["formulas"] = {i: catalog["formulas"][i] for i in ids if i in catalog["formulas"]}
    put("formulas/catalog.json", dump(catalog))
    graph = store.read_json("formulas/graph.json")[0]
    graph["links"] = [l for l in graph["links"] if l["from"] in keep and l["to"] in keep]
    graph["nodes"] = [n for n in graph["nodes"] if n["id"] in keep]
    put("formulas/graph.json", dump(graph))
    claims = store.read_json("published-claims.json")[0]
    claims["formulas"] = [c for c in claims["formulas"] if c["id"] in KEEP_CLAIMS]
    for c in claims["formulas"]:
        c.pop("runs", None)
    put("published-claims.json", dump(claims))
    for i in PURE:
        pure = store.read_json(f"formulas/pure/{i}.json")[0]
        put(f"formulas/pure/{i}.json", dump({
            "id": i, "about": "Test fixture: only the constant values of the real pure-form file.",
            "exact_definition": {"constant_values": pure["exact_definition"].get("constant_values") or {}},
            "formulas_on_record": [], "all_checks_passed": True}))
    (OUT.parent / "README.md").write_text(
        "# Test fixtures\n\n"
        f"`site/` is a cut of https://stoodfast.com (site release {manifest.get('release')}), served to both test suites as if it\n"
        "were the site. Built by `scripts/build_fixtures.py`; do not edit by hand.\n\n"
        f"- **Copied byte for byte** ({len(verbatim)} files, each checked against the site's `manifest.json`): formula records,\n"
        "  every audited claim, the claims index and the audit word index with all their parts, and the\n"
        "  small index files (names, words, symbols, fields, title lists)\n"
        "  that the conformance cases read.\n"
        "- **Cut down to the formulas in the fixture:** `formulas/catalog.json`, `formulas/graph.json`,\n"
        "  `published-claims.json` (four claims, without the prover runs).\n"
        "- **Reduced:** `formulas/pure/*.json` hold only the constant values of the real files.\n\n"
        "`overlay/` holds older-style flat index files in three different shapes, to test the tolerant reader.\n\n"
        "`exact-as-written/` is laid over `site/` for a second set of tests: files of a build of the site whose status\n"
        "wording is \"exact as written\" instead of the bare word \"exact\" (the catalogue, the title and field lists,\n"
        "a few records and one audit), taken byte for byte from that build (`build_fixtures.py --next-site <folder>`).\n\n"
        "`exact-inputs/` and `float-inputs/` are laid over `site/` too: the same few records in the two shapes of test values.\n"
        "In the first (`test_values_version` 2) each input is the exact decimal shown and each value says how many digits are\n"
        "known, and how; in the second, the shape before it, the inputs are float64 numbers in their shortest form. Both are\n"
        "byte for byte from a build of the site (`--exact-inputs-site <folder>`, `--float-inputs-site <folder>`), and both\n"
        "must keep working, whichever one the live site has.\n\n"
        "The data is licensed CC BY 4.0: Stoodfast (stoodfast.com), by Mark Hallam.\n", encoding="utf-8")
    if final.exists():
        shutil.rmtree(final)
    OUT.rename(final)
    OUT = final
    if next_site:
        write_as_written(OUT, Path(next_site))
    total = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    print(json.dumps({"files": sum(1 for p in OUT.rglob("*") if p.is_file()), "records": len(ids), "bytes": total,
                      "verbatim": len(verbatim), "not_in_manifest": unverified, "site_release": manifest.get("release")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
