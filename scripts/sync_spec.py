#!/usr/bin/env python3
"""Copy the shared spec into the packages that bundle it. Run after editing spec/*.json.

    python scripts/sync_spec.py          # copy
    python scripts/sync_spec.py --check  # exit 1 if a copy is out of date (used by the tests)
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COPIES = [("spec/actions.json", "python/src/stoodfast/data/actions.json"),
          ("spec/constants.json", "python/src/stoodfast/data/constants.json"),
          ("spec/actions.json", "js/src/spec/actions.json"),
          ("spec/constants.json", "js/src/spec/constants.json")]


def main() -> int:
    check = "--check" in sys.argv
    stale = []
    for src, dst in COPIES:
        a, b = ROOT / src, ROOT / dst
        if not b.exists() or a.read_bytes() != b.read_bytes():
            stale.append(dst)
            if not check:
                b.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(a, b)
    if check and stale:
        print("out of date: " + ", ".join(stale))
        return 1
    print("in sync" if not stale else "copied: " + ", ".join(stale))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
