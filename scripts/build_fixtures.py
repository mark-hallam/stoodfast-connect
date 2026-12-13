#!/usr/bin/env python3
"""Cut a small copy of the site out of the bundled snapshot, for tests.

Both test suites (pytest and the Node test runner) serve spec/fixtures/site as
if it were stoodfast.com, so the Python and TypeScript implementations are held
to the same data and the same expected answers (spec/conformance.json).
Record files are byte-for-byte copies of what the site served.
"""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "spec" / "fixtures" / "site"
RECORDS = ["hall-factor", "colebrook-friction-factor", "haaland-friction-factor", "kepler", "zt-seebeck",
           "wiedemann-franz", "rectangular-matrix-multiplication-exponent-reported",
           "crossing-number-complete-bipartite-zarankiewicz", "a-weighting-frequency-response", "metals-lattice",
           "blackbody", "seebeck-mass", "ackeret-supersonic-airfoil-lift", "debye-heat-capacity"]
CLAIMS = ["colebrook-swamee-jain", "colebrook-haaland", "voigt-olivero-longbothum", "cooper-jacob"]
PURE = ["hall-factor", "kepler"]                     # carry constant_values for e, k_B and G


def main() -> int:
    z = zipfile.ZipFile(ROOT / "python/src/stoodfast/data/snapshot.zip")
    OUT.mkdir(parents=True, exist_ok=True)

    def put(path: str, data: bytes):
        target = OUT / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def dump(obj) -> bytes:
        return (json.dumps(obj, indent=1, ensure_ascii=False) + "\n").encode("utf-8")

    catalog = json.loads(z.read("formulas/catalog.json"))
    keep = sorted(set(RECORDS) | set(sorted(catalog["formulas"])[:25]))
    catalog["formulas"] = {i: catalog["formulas"][i] for i in keep}
    put("formulas/catalog.json", dump(catalog))
    for i in RECORDS:
        put(f"formulas/{i}.json", z.read(f"formulas/{i}.json"))
    graph = json.loads(z.read("formulas/graph.json"))
    ids = set(keep)
    graph["links"] = [l for l in graph["links"] if l["from"] in ids and l["to"] in ids]
    graph["nodes"] = [n for n in graph["nodes"] if n["id"] in ids]
    put("formulas/graph.json", dump(graph))
    claims = json.loads(z.read("published-claims.json"))
    claims["formulas"] = [c for c in claims["formulas"] if c["id"] in CLAIMS]
    for c in claims["formulas"]:
        c.pop("runs", None)
    put("published-claims.json", dump(claims))
    put("llms.txt", z.read("llms.txt"))
    site = json.loads(z.read("stoodfast.json"))
    put("stoodfast.json", dump(site))
    constants = json.loads(z.read("derived/constants.json"))["constants"]
    for i in PURE:
        record = json.loads(z.read(f"formulas/{i}.json"))
        names = (record["pure"]["exact_definition"].get("constants") or [])
        put(f"formulas/pure/{i}.json", dump({
            "id": i, "about": "Test fixture: only the constant values of the real pure-form file.",
            "exact_definition": {"constant_values": {n: constants[n]["value"] for n in names}},
            "formulas_on_record": [], "all_checks_passed": True}))
    total = sum(p.stat().st_size for p in OUT.rglob("*") if p.is_file())
    print(f"{len(keep)} catalogue entries, {len(RECORDS)} records, {len(claims['formulas'])} claims, {total} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
