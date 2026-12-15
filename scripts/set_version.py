#!/usr/bin/env python3
"""Set the version of the `stoodfast` Python package.

    python scripts/set_version.py 0.1.20261215
    python scripts/set_version.py --show

Writes the version into python/pyproject.toml and python/src/stoodfast/__init__.py, and nothing else.
A release job calls this before building, so the number is chosen at release time (for example
0.1.<YYYYMMDD> for a weekly data release) and is never edited by hand. `stoodfast-mcp` accepts any
0.1.x release from 0.1.1 on, so it does not need a new release each time.

Standard library only.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# what PyPI accepts for a public release: N.N.N, optionally a pre-release, post-release or dev marker
VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+((a|b|rc)[0-9]+)?(\.post[0-9]+)?(\.dev[0-9]+)?$")
FILES = (("python/pyproject.toml", re.compile(r'^(version = ")([^"]+)(")$', re.M)),
         ("python/src/stoodfast/__init__.py", re.compile(r'^(__version__ = ")([^"]+)(")$', re.M)))


def current(root: Path = ROOT) -> dict:
    return {path: pattern.search((root / path).read_text(encoding="utf-8")).group(2) for path, pattern in FILES}


def set_version(version: str, root: Path = ROOT) -> dict:
    if not VERSION.match(version):
        raise ValueError(f"{version!r} is not a version PyPI accepts (expected something like 0.1.20261215)")
    changed = {}
    for path, pattern in FILES:
        text = (root / path).read_text(encoding="utf-8")
        if len(pattern.findall(text)) != 1:
            raise ValueError(f"{path}: expected exactly one version line")
        new = pattern.sub(lambda m: m.group(1) + version + m.group(3), text)
        changed[path] = pattern.search(text).group(2)
        if new != text:
            (root / path).write_text(new, encoding="utf-8")
    return changed


def main(argv) -> int:
    if len(argv) != 2 or argv[1] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if len(argv) == 2 else 2
    if argv[1] == "--show":
        for path, version in current().items():
            print(f"{path}: {version}")
        return 0
    try:
        before = set_version(argv[1])
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    for path, old in before.items():
        print(f"{path}: {old} -> {argv[1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
