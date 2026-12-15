#!/usr/bin/env python3
"""Check the vendored third-party files against the hashes recorded beside them.

    python scripts/check_vendor.py              the files in js/src/vendor match js/src/vendor/README.md
    python scripts/check_vendor.py --registry   ... and match the same files in the npm registry's tarball

Standard library only. --registry downloads decimal.js-<version>.tgz from registry.npmjs.org, checks its sha512
against the integrity value recorded in the README, and compares the files inside with the vendored ones (after the one documented change: see as_kept_here).
"""
from __future__ import annotations

import base64
import hashlib
import io
import re
import sys
import tarfile
import urllib.request
from pathlib import Path

VENDOR = Path(__file__).resolve().parent.parent / "js" / "src" / "vendor"
IN_TARBALL = {"decimal.mjs": "package/decimal.mjs", "decimal.d.mts": "package/decimal.d.ts", "decimal.LICENCE.md": "package/LICENCE.md"}


def as_kept_here(name: str, upstream: bytes) -> bytes:
    """The upstream file as this repository keeps it. One change, to one file: the author's e-mail address is removed
    from the comment at the top of decimal.mjs (the copyright line stays). Nothing else differs."""
    if name != "decimal.mjs":
        return upstream
    changed, n = re.subn(rb"(Copyright \(c\) \d{4} Michael Mclaughlin) <[^>\n]+>", rb"\1", upstream, count=1)
    if n != 1:
        raise SystemExit("the upstream decimal.mjs no longer has the banner line this check expects: review it by hand")
    return changed


def main(argv) -> int:
    readme = (VENDOR / "README.md").read_text(encoding="utf-8")
    recorded = dict(re.findall(r"^\| (\S+) \| ([0-9a-f]{64}) \|$", readme, re.M))
    bad = []
    for name in sorted(IN_TARBALL):
        got = hashlib.sha256((VENDOR / name).read_bytes()).hexdigest()
        if recorded.get(name) != got:
            bad.append(f"{name}: {got} is not the hash recorded in js/src/vendor/README.md")
    extra = sorted(p.name for p in VENDOR.iterdir() if p.name not in IN_TARBALL and p.name != "README.md")
    if extra:
        bad.append("files with no recorded hash: " + ", ".join(extra))
    if "--registry" in argv and not bad:
        version = re.search(r"decimal\.js-([0-9.]+)\.tgz", readme).group(1)
        integrity = re.search(r"`(sha512-[A-Za-z0-9+/=]+)`", readme).group(1)
        with urllib.request.urlopen(f"https://registry.npmjs.org/decimal.js/-/decimal.js-{version}.tgz", timeout=60) as r:
            data = r.read()
        if "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode() != integrity:
            bad.append("the registry's tarball does not match the recorded integrity value")
        else:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
                for name, inside in IN_TARBALL.items():
                    if as_kept_here(name, tar.extractfile(inside).read()) != (VENDOR / name).read_bytes():
                        bad.append(f"{name} differs from {inside} in the registry's tarball")
    if bad:
        print("vendored files do not check out:\n  " + "\n  ".join(bad))
        return 1
    print(f"vendored files match their recorded hashes" + (" and the npm registry's tarball" if "--registry" in argv else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
