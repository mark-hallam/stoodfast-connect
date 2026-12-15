#!/usr/bin/env bash
# Put everything that must travel with stoodfast-arb.wasm into wasm/release/: the file, its complete corresponding source
# (the three pinned archives, the driver and the build script) and the licence texts. Nothing is uploaded.
#
#   wasm/release.sh
#   gh release create arb-wasm-1 wasm/release/* --title ... --notes-file wasm/release/README.txt       (see PUBLISHING.md)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/versions.env"
python3 "$HERE/../scripts/check_wasm.py"
OUT="$HERE/release"
rm -rf "$OUT" && mkdir -p "$OUT"
cp "$HERE/dist/stoodfast-arb.wasm" "$OUT/"
for name in FLINT GMP MPFR; do
  url="${name}_URL"; sum="${name}_SHA256"; file="$OUT/$(basename "${!url}")"; have="${BUILD_DIR:-$HERE/build}/archives/$(basename "${!url}")"
  if [ -f "$have" ]; then cp "$have" "$file"; else curl -fsSL --retry 3 -o "$file" "${!url}"; fi
  got="$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$file")"
  [ "$got" = "${!sum}" ] || { echo "$name: the archive's SHA-256 is not the pinned one; stopped" >&2; exit 1; }
done
cp "$HERE/licenses/LGPL-3.0.txt" "$HERE/licenses/GPL-3.0.txt" "$HERE/licenses/OTHER-NOTICES.txt" "$OUT/"
tar -czf "$OUT/stoodfast-arb-driver-and-build.tar.gz" -C "$HERE/.." wasm/arb_driver.c wasm/build.sh wasm/release.sh wasm/versions.env \
  wasm/SHA256SUMS wasm/README.md wasm/LICENSING.md wasm/licenses js/src/arb.ts scripts/check_wasm.py LICENSE NOTICE
cat > "$OUT/README.txt" <<TEXT
stoodfast-arb.wasm is the engine with which the hosted Stoodfast calculator proves digits: rigorous ball arithmetic,
compiled to WebAssembly.

It contains FLINT $FLINT_VERSION (with Arb), GMP $GMP_VERSION and MPFR $MPFR_VERSION. These libraries, and their use here, are covered by
the GNU Lesser General Public License, version 3 or later (LGPL-3.0.txt, GPL-3.0.txt). The small driver is under the
Apache License 2.0. Notices for the C run-time library are in OTHER-NOTICES.txt.

The complete source is here: the three library archives, unchanged, and stoodfast-arb-driver-and-build.tar.gz (driver,
build script with every flag, pinned versions, how to rebuild with a changed library: wasm/LICENSING.md).

SHA-256 of stoodfast-arb.wasm: $(cut -d' ' -f1 "$HERE/SHA256SUMS")
TEXT
(cd "$OUT" && for f in *; do python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest()+"  "+sys.argv[1])' "$f"; done) > "$HERE/release.sums" && mv "$HERE/release.sums" "$OUT/SHA256SUMS"
ls -l "$OUT"
