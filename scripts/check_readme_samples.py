#!/usr/bin/env python3
"""Check that every sample output shown in the READMEs is what the product prints.

    python scripts/check_readme_samples.py            exit 1 if a documented sample no longer matches
    python scripts/check_readme_samples.py --write    run the commands and rewrite the samples

A sample is a fenced block that follows a marker comment. The marker names the real command:

    <!-- sample: stoodfast eval hall-factor S=0.0001 --digits 12 | lines 1-5 -->
    <!-- sample: stoodfast accuracy hall-factor --json | pick ok,action,data.status,data.quote -->
    <!-- sample-js: get_accuracy {"id":"hall-factor"} | pick data.status,data.quote -->

`stoodfast ...` runs the Python command line; `sample-js` runs an action of the TypeScript package
(js/scripts/sample.ts). Both read spec/fixtures/site, the cut of stoodfast.com the tests use, so a sample
changes only when the code or the fixtures do, never with the day's data. `| lines a-b` keeps those lines
of the output; `| pick a.b,c` keeps those paths of a JSON result. A block for the command line starts with
the command itself on a `$ ` line.

A sample shows the mpmath calculator unless its command says `--proven`: then it shows the proven-digits calculator,
and is left as it is (and counted as skipped) where python-flint is not installed.

Standard library only (and the repository's own packages).
"""
from __future__ import annotations

import contextlib
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python" / "src"))
DOCUMENTS = ("README.md", "python/README.md", "js/README.md", "mcp-npx/README.md", "python/stoodfast-mcp/README.md")
MARKER = re.compile(r"<!-- (sample|sample-js): (.+?) -->\n```([a-z]*)\n(.*?)```\n", re.S)


def fixture_library(folder: Path):
    """A Library over a cache filled from spec/fixtures/site, served on this machine for the one update."""
    from stoodfast import Library, Store
    root = folder / "site"
    shutil.copytree(ROOT / "spec/fixtures/site", root)

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(root), **k)

        def log_message(self, *a):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        Store(mode="live", base_url=f"http://127.0.0.1:{server.server_address[1]}", cache_dir=folder / "cache", snapshot=None).update()
    finally:
        server.shutdown()
        server.server_close()
    return Library(Store(mode="offline", base_url="https://stoodfast.com", cache_dir=folder / "cache", snapshot=None))


def pick(value, paths: list):
    out: dict = {}
    for path in paths:
        src, dst, parts = value, out, path.split(".")
        for i, part in enumerate(parts):
            if not isinstance(src, dict) or part not in src:
                raise SystemExit(f"sample: the result has no {path!r}")
            src = src[part]
            if i == len(parts) - 1:
                dst[part] = src
            else:
                dst = dst.setdefault(part, {})
    return out


class Skipped(Exception):
    pass


def run_sample(kind: str, spec: str, library) -> str:
    command, *filters = [p.strip() for p in spec.split(" | ")]
    if kind == "sample":
        from stoodfast import proven
        if "--proven" in command.split() and not proven.available():
            raise Skipped(command)
        os.environ["STOODFAST_BACKEND"] = "auto" if "--proven" in command.split() else "mpmath"
        if not command.startswith("stoodfast "):
            raise SystemExit(f"sample: only the stoodfast command line is run here: {command!r}")
        import shlex
        import stoodfast.cli as cli
        cli.Library = lambda *a, **k: library                    # the command line, over the fixture site
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = cli.main(shlex.split(command)[1:])
        if code != 0:
            raise SystemExit(f"sample: {command!r} exited with {code}")
        text, shown = buffer.getvalue().rstrip("\n"), f"$ {command}\n"
    else:
        action, _, args = command.partition(" ")
        done = subprocess.run(["node", str(ROOT / "js/scripts/sample.ts"), action, args or "{}"], capture_output=True, text=True, cwd=ROOT / "js")
        if done.returncode != 0:
            raise SystemExit(f"sample-js: {command!r} failed: {done.stderr[-300:]}")
        text, shown = done.stdout.rstrip("\n"), ""
    for f in filters:
        name, _, arg = f.partition(" ")
        if name == "lines":
            first, _, last = arg.partition("-")
            text = "\n".join(text.split("\n")[int(first) - 1:int(last or first)])
        elif name == "pick":
            text = json.dumps(pick(json.loads(text), [p.strip() for p in arg.split(",")]), indent=2, ensure_ascii=False)
        else:
            raise SystemExit(f"sample: unknown filter {f!r}")
    return shown + text + "\n"


def main(argv) -> int:
    write = "--write" in argv
    stale, skipped, count = [], [], 0
    with tempfile.TemporaryDirectory(prefix="stoodfast-samples-") as tmp:
        library = fixture_library(Path(tmp))
        for name in DOCUMENTS:
            path = ROOT / name
            text = path.read_text(encoding="utf-8")

            def replace(m):
                nonlocal count
                count += 1
                try:
                    fresh = run_sample(m.group(1), m.group(2), library)
                except Skipped:
                    skipped.append(f"{name}: {m.group(2)}")
                    return m.group(0)
                if fresh != m.group(4):
                    stale.append(f"{name}: {m.group(2)}")
                return f"<!-- {m.group(1)}: {m.group(2)} -->\n```{m.group(3)}\n{fresh}```\n"
            new = MARKER.sub(replace, text)
            if write and new != text:
                path.write_text(new, encoding="utf-8")
    if count == 0:
        print("no samples found")
        return 1
    if stale and not write:
        print("samples that no longer match what the product prints:\n  " + "\n  ".join(stale)
              + "\nrun: python scripts/check_readme_samples.py --write")
        return 1
    print(f"{count} samples " + (f"checked; {len(stale)} rewritten" if write else "match what the product prints")
          + (f" ({len(skipped)} not run: they show proven digits and python-flint is not installed)" if skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
