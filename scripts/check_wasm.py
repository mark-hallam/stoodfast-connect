#!/usr/bin/env python3
"""Check the proving engine, wasm/dist/stoodfast-arb.wasm, against the SHA-256 recorded in wasm/SHA256SUMS.

    python scripts/check_wasm.py                    the file is there and is the published one
    python scripts/check_wasm.py --fetch            take it from this repository's release page first, if it is not there
    python scripts/check_wasm.py --record           after a deliberate change of versions.env, build.sh or the driver:
                                                    write the hash of the file just built into wasm/SHA256SUMS
    python scripts/check_wasm.py --allow-changed    your own build (also: ARB_WASM=changed): say so, and accept it

The engine is FLINT, GMP and MPFR (LGPL, version 3 or later) with a small driver; it is not kept in git. It is built
by wasm/build.sh or downloaded with --fetch. `npx wrangler deploy` runs this check first and stops if it fails.
The check also refuses a file that imports anything beyond the few doors the Worker gives it. Standard library only.
"""
from __future__ import annotations

import hashlib
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILE = ROOT / "wasm" / "dist" / "stoodfast-arb.wasm"
SUMS = ROOT / "wasm" / "SHA256SUMS"
RELEASE = "https://github.com/mark-hallam/stoodfast-connect/releases/download/arb-wasm-1/stoodfast-arb.wasm"
# what the engine may ask of the program that loads it: two ways to stop, and the C library's doors, behind which is nothing
IMPORTS = {"env.out_of_fuel", "env.library_error", "env.emscripten_notify_memory_growth",
           "env.__syscall_unlinkat", "env.__syscall_rmdir"}
WASI = "wasi_snapshot_preview1."


def recorded() -> str:
    m = re.search(r"^([0-9a-f]{64})  stoodfast-arb\.wasm$", SUMS.read_text(encoding="utf-8"), re.M)
    if not m:
        raise SystemExit("wasm/SHA256SUMS has no line for stoodfast-arb.wasm")
    return m.group(1)


def imports(data: bytes) -> list:
    """The names a WebAssembly file imports (its import section, read directly)."""
    if data[:8] != b"\0asm\x01\0\0\0":
        raise SystemExit("not a WebAssembly file")
    at = 8

    def number():
        nonlocal at
        out = shift = 0
        while True:
            b = data[at]
            at += 1
            out |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                return out

    def name():
        nonlocal at
        n = number()
        at += n
        return data[at - n:at].decode("utf-8")
    while at < len(data):
        kind = data[at]
        at += 1
        size = number()
        end = at + size
        if kind == 2:
            found = []
            for _ in range(number()):
                found.append(name() + "." + name())
                what = data[at]
                at += 1
                if what == 0:
                    number()
                else:
                    raise SystemExit(f"the engine imports something that is not a function: {found[-1]}")
            return found
        at = end
    return []


def main(argv) -> int:
    if "-h" in argv or "--help" in argv:
        print(__doc__.strip())
        return 0
    changed = "--allow-changed" in argv or os.environ.get("ARB_WASM") == "changed"
    if "--fetch" in argv and not FILE.is_file():
        try:
            with urllib.request.urlopen(RELEASE, timeout=120) as r:
                data = r.read()
        except OSError as e:
            print(f"could not download {RELEASE}: {e}", file=sys.stderr)
            return 1
        if hashlib.sha256(data).hexdigest() != recorded():
            print("the downloaded file is not the one recorded in wasm/SHA256SUMS; nothing was kept", file=sys.stderr)
            return 1
        FILE.parent.mkdir(parents=True, exist_ok=True)
        FILE.write_bytes(data)
    if not FILE.is_file():
        print("wasm/dist/stoodfast-arb.wasm is not here. Build it (wasm/build.sh) or take the published one:\n"
              "  python scripts/check_wasm.py --fetch", file=sys.stderr)
        return 1
    data = FILE.read_bytes()
    got = hashlib.sha256(data).hexdigest()
    odd = [i for i in imports(data) if i not in IMPORTS and not i.startswith(WASI)]
    if odd:
        print("the engine asks for things the Worker does not give: " + ", ".join(odd), file=sys.stderr)
        return 1
    if "--record" in argv:
        old = SUMS.read_text(encoding="utf-8")
        SUMS.write_text(re.sub(r"^[0-9a-f]{64}(  stoodfast-arb\.wasm)$", got + r"\1", old, flags=re.M), encoding="utf-8")
    if got != recorded():
        if changed:
            print(f"the engine is a changed build, not the published one (SHA-256 {got}); accepted because you said so")
            return 0
        print(f"wasm/dist/stoodfast-arb.wasm has SHA-256 {got},\nnot the recorded {recorded()}", file=sys.stderr)
        return 1
    print(f"the proving engine is the recorded one: {len(data):,} bytes, SHA-256 {got}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
