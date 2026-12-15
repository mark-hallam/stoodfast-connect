#!/usr/bin/env python3
"""Build the offline snapshot bundled with the Python package.

Fetches the live site into a fresh cache through the package's own update code
(one code path), then packs it as python/src/stoodfast/data/snapshot.zip with a
manifest of SHA-256 hashes of the exact bytes served.

    python scripts/build_snapshot.py            # from the repository root
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python" / "src"))

from stoodfast.store import Store  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=str(ROOT / "python/src/stoodfast/data/snapshot.zip"))
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--work", default=None, help="cache directory to (re)use; default: a temporary one")
    args = ap.parse_args()
    work = Path(args.work) if args.work else Path(tempfile.mkdtemp(prefix="stoodfast-snapshot-"))
    store = Store(mode="live", base_url=args.base_url, cache_dir=work, snapshot=None)
    summary = store.update(progress=lambda m: print(m, file=sys.stderr))
    if summary["failed_count"] or summary["integrity"]["mismatched"]:
        print(f"{summary['failed_count']} files failed to download or did not match the site's manifest "
              f"({summary['integrity']['mismatched'][:5]}); not writing a partial snapshot", file=sys.stderr)
        return 1
    man = json.loads((work / "manifest.json").read_text(encoding="utf-8"))
    site = json.loads((work / "site/stoodfast.json").read_text(encoding="utf-8"))
    retrieved = datetime.now(timezone.utc)
    # Not bundled: pure-form files (only their constants are needed, kept in derived/constants.json), the name
    # index shards (folded into derived/search-index.json) and the site's own manifest (checked at build time).
    # Bundled as served: the site's word index (formulas/keywords/), so an offline search follows the same
    # lists as the hosted connector, and the claims index and audit word index with their parts.
    left_out = ("formulas/pure/", "formulas/aliases/")
    files = {p: {"sha256": e["sha256"], "bytes": e["bytes"], "retrieved": e["retrieved"]}
             for p, e in sorted(man["files"].items())
             if not p.startswith(left_out) and p not in ("manifest.json", "formulas/aliases.json")}
    manifest = {
        "about": "Offline snapshot of stoodfast.com for the stoodfast Python package. Each sha256 is of the exact "
                 "bytes served at <base_url>/<path> on the retrieval date; derived/* files are built locally.",
        "snapshot_version": retrieved.strftime("%Y.%m.%d"),
        "retrieved": retrieved.isoformat(timespec="seconds"),
        "base_url": store.base_url,
        "site_generated": site.get("generated"),
        "site_release": summary["integrity"]["site_release"],
        "integrity": {"checked_against": "manifest.json of the site" if summary["integrity"]["manifest"] else None,
                      "files_verified": summary["integrity"]["files_verified"]},
        "formulas": summary["formulas"],
        "site_indexes": summary["site_indexes"],
        "license": {"spdx": "CC-BY-4.0", "url": "https://creativecommons.org/licenses/by/4.0/",
                    "attribution": "Stoodfast (stoodfast.com), by Mark Hallam"},
        "files": files,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("manifest.json", json.dumps(manifest, indent=1, sort_keys=True))
        z.writestr("LICENSE-DATA.txt",
                   "The Stoodfast data in this snapshot is licensed under Creative Commons Attribution 4.0 "
                   "International (CC BY 4.0): https://creativecommons.org/licenses/by/4.0/\n"
                   "Attribution: Stoodfast (stoodfast.com), by Mark Hallam\n"
                   "Where a record carries its own license field, that field governs that record.\n")
        for p in files:
            z.write(work / "site" / p, p)
    print(json.dumps({"snapshot": str(out.relative_to(ROOT)) if out.is_relative_to(ROOT) else out.name,
                      "bytes": out.stat().st_size, "files": len(files), "formulas": summary["formulas"],
                      "version": manifest["snapshot_version"], "integrity": summary["integrity"],
                      "update": {k: summary[k] for k in ("claims", "changed", "unchanged", "absent", "seconds", "derived")}}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
