#!/usr/bin/env python3
"""Scan the repository for things that must never be published: local folder paths,
personal e-mail addresses, keys and tokens. Scans tracked files, and with --history
every commit's message and changes too. Exit status 1 when anything is found.

    python scripts/leak_scan.py            # files in the working tree that git tracks
    python scripts/leak_scan.py --history  # also the whole history and its commit messages

Run it before every push or publish. It complements, and does not replace, any
pre-push guard on the publishing machine.
"""
from __future__ import annotations

import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = {
    "home folder path": re.compile(r"/(?:Users|home)/[A-Za-z][A-Za-z0-9._-]+/|[A-Z]:\\\\Users\\\\"),
    "private temp path": re.compile(r"/private/(?:tmp|var)/[^\s\"']+"),
    "e-mail address": re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "token or key": re.compile(r"\b(?:ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|sk-[A-Za-z0-9_-]{20,}|pypi-[A-Za-z0-9_-]{40,}"
                               r"|npm_[A-Za-z0-9]{30,}|hf_[A-Za-z0-9]{30,}|AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,})\b"),
    "secret assignment": re.compile(r"(?i)\b(?:api[_-]?key|secret|password|passwd|auth[_-]?token)\b\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']"),
}
ALLOWED_EMAILS = re.compile(r"(?i)(?:@users\.noreply\.github\.com|^noreply@anthropic\.com$|@example\.(?:com|org|test|invalid)$|^git@github\.com$)")
SKIP_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".parquet", ".tgz", ".gz", ".whl", ".ico", ".lock")
# Files that hold the site's public data verbatim (names of authors and labs in citations are part of the data).
PUBLIC_DATA = ("spec/fixtures/", "dataset/example/")


def scan_text(where: str, text: str, findings: list, data: bool = False) -> None:
    for name, pattern in PATTERNS.items():
        for m in pattern.finditer(text):
            hit = m.group(0)
            if name == "e-mail address" and (ALLOWED_EMAILS.search(hit) or data):
                continue
            if name == "secret assignment" and data:
                continue
            line = text.count("\n", 0, m.start()) + 1
            findings.append(f"{where}:{line}: {name}: {hit[:80]}")


def main() -> int:
    findings: list = []
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split("\n")
    for rel in filter(None, files):
        path = ROOT / rel
        if not path.is_file() or rel == "scripts/leak_scan.py":
            continue
        if rel.endswith(".zip"):
            with zipfile.ZipFile(path) as z:
                for name in z.namelist():
                    scan_text(f"{rel}!{name}", z.read(name).decode("utf-8", "replace"), findings, data=True)
            continue
        if rel.endswith(SKIP_SUFFIXES):
            continue
        scan_text(rel, path.read_text(encoding="utf-8", errors="replace"), findings, data=rel.startswith(PUBLIC_DATA))
    if "--history" in sys.argv:
        log = subprocess.run(["git", "log", "--all", "-p", "--format=commit %H%n%an <%ae>%n%cn <%ce>%n%B", "--", ".",
                              ":(exclude)*.zip", ":(exclude)spec/fixtures", ":(exclude)dataset/example", ":(exclude)scripts/leak_scan.py"],
                             cwd=ROOT, capture_output=True, text=True, errors="replace").stdout
        scan_text("git history", log, findings)
    for f in findings[:200]:
        print(f)
    print(f"{len(findings)} finding(s)" if findings else "clean: no local paths, personal e-mail addresses, keys or tokens found")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
