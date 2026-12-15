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


def main() -> int:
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
        "The data is licensed CC BY 4.0: Stoodfast (stoodfast.com), by Mark Hallam.\n", encoding="utf-8")
    total = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    print(json.dumps({"files": sum(1 for p in OUT.rglob("*") if p.is_file()), "records": len(ids), "bytes": total,
                      "verbatim": len(verbatim), "not_in_manifest": unverified, "site_release": manifest.get("release")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
