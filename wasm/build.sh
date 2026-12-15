#!/usr/bin/env bash
# Build wasm/dist/stoodfast-arb.wasm from source: FLINT (with Arb), GMP, MPFR and arb_driver.c.
#
#   wasm/build.sh                     build in wasm/build (about 10 minutes the first time; 3 GB of disk)
#   BUILD_DIR=/some/folder wasm/build.sh
#   EMSDK=/path/to/emsdk wasm/build.sh        use an Emscripten SDK that is already installed there
#   FLINT_SRC=... GMP_SRC=... MPFR_SRC=...    use your own source folder in place of a pinned archive (see LICENSING.md)
#
# Needs: bash, git, curl, tar with xz, make, m4, python3, and the machine's own C compiler (GMP builds small table
# generators with it). Every version is pinned in versions.env and every archive is checked by SHA-256.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/versions.env"
BUILD="${BUILD_DIR:-$HERE/build}"
mkdir -p "$BUILD/archives" "$BUILD/src" "$HERE/dist"
BUILD="$(cd "$BUILD" && pwd -P)"
OUT="$BUILD/out"
JOBS="${JOBS:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)}"

sha256() { python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$1"; }

# ---- sources: pinned archives, or folders the caller names ----
fetch() {   # name url sha256
  local file="$BUILD/archives/$(basename "$2")"
  [ -f "$file" ] && [ "$(sha256 "$file")" = "$3" ] || curl -fsSL --retry 3 -o "$file" "$2"
  if [ "$(sha256 "$file")" != "$3" ]; then echo "$1: the archive's SHA-256 is not the pinned one; stopped" >&2; exit 1; fi
}
place() {   # name version url sha256 own-folder
  rm -rf "$BUILD/src/$1"
  if [ -n "${5:-}" ]; then echo "$1: using $5 (not the pinned release)"; cp -R "$5" "$BUILD/src/$1"; return; fi
  fetch "$1" "$3" "$4"
  mkdir -p "$BUILD/src/$1" && tar -xf "$BUILD/archives/$(basename "$3")" -C "$BUILD/src/$1" --strip-components 1
}
built() { [ "${RESUME:-}" = 1 ] && [ -f "$OUT/lib/lib$1.a" ]; }      # RESUME=1: keep the libraries an earlier run finished
[ "${RESUME:-}" = 1 ] || rm -rf "$OUT"
built gmp   || place gmp   "$GMP_VERSION"   "$GMP_URL"   "$GMP_SHA256"   "${GMP_SRC:-}"
built mpfr  || place mpfr  "$MPFR_VERSION"  "$MPFR_URL"  "$MPFR_SHA256"  "${MPFR_SRC:-}"
built flint || place flint "$FLINT_VERSION" "$FLINT_URL" "$FLINT_SHA256" "${FLINT_SRC:-}"

# ---- the compiler ----
if [ -z "${EMSDK:-}" ]; then
  EMSDK="$BUILD/emsdk"
  [ -d "$EMSDK/.git" ] || git clone -q "$EMSDK_REPO" "$EMSDK"
  git -C "$EMSDK" checkout -q "$EMSDK_COMMIT"
  (cd "$EMSDK" && ./emsdk install "$EMSDK_VERSION" && ./emsdk activate "$EMSDK_VERSION") >"$BUILD/emsdk.log" 2>&1
fi
export EMSDK_QUIET=1
set +u; source "$EMSDK/emsdk_env.sh"; set -u
if ! grep -q "$EMSCRIPTEN_RELEASE" "$EMSDK/upstream/.emsdk_version"; then
  echo "the Emscripten SDK in use is not release $EMSDK_VERSION ($EMSCRIPTEN_RELEASE); stopped" >&2; exit 1
fi

# ---- the three libraries, unchanged ----
# COUNT makes every function of the libraries call __sanitizer_cov_trace_pc when it is entered: that call, in
# arb_driver.c, is how work is counted. It is given to make and not to configure, whose test programs have no driver;
# where they are linked with a library that is already built, an empty stand-in for the call (never part of the result)
# takes its place.
BASE="-O2 -ffile-prefix-map=$BUILD=."
COUNT="-fsanitize-coverage=func,trace-pc"
STANDIN="-L$BUILD/standin -lstandin"
mkdir -p "$BUILD/standin"
echo 'void __sanitizer_cov_trace_pc(void) {}' > "$BUILD/standin/standin.c"
(cd "$BUILD/standin" && emcc -O2 -c standin.c -o standin.o && rm -f libstandin.a && emar rcs libstandin.a standin.o)
WASM=wasm32-unknown-emscripten
run() { local log="$BUILD/$1.log"; shift; "$@" >>"$log" 2>&1 || { echo "failed; the end of $log:" >&2; tail -20 "$log" >&2; exit 1; }; }
if ! built gmp; then
  echo "== GMP $GMP_VERSION"; : > "$BUILD/gmp.log"; cd "$BUILD/src/gmp"
  CC_FOR_BUILD=cc run gmp emconfigure ./configure --host none --disable-assembly --disable-shared --enable-static --prefix="$OUT" CFLAGS="$BASE"
  run gmp emmake make -j"$JOBS" CFLAGS="$BASE $COUNT"
  run gmp emmake make install CFLAGS="$BASE $COUNT"
fi
if ! built mpfr; then
  echo "== MPFR $MPFR_VERSION"; : > "$BUILD/mpfr.log"; cd "$BUILD/src/mpfr"
  run mpfr emconfigure ./configure --host=$WASM --disable-thread-safe --disable-shared --enable-static --with-gmp="$OUT" --prefix="$OUT" CFLAGS="$BASE" LIBS="$STANDIN"
  run mpfr emmake make -j"$JOBS" -C src CFLAGS="$BASE $COUNT"
  run mpfr emmake make -C src install CFLAGS="$BASE $COUNT"
fi
if ! built flint; then
  echo "== FLINT $FLINT_VERSION"; : > "$BUILD/flint.log"; cd "$BUILD/src/flint"
  run flint emconfigure ./configure --host=$WASM --disable-assembly --disable-pthread --disable-thread-safe --disable-debug --disable-shared --enable-static \
    --with-gmp="$OUT" --with-mpfr="$OUT" --prefix="$OUT" CFLAGS="$BASE" LIBS="$STANDIN"
  run flint emmake make -j"$JOBS" CFLAGS="$BASE $COUNT -std=c11"
  run flint emmake make install CFLAGS="$BASE $COUNT -std=c11"
fi
cd "$HERE"

# ---- the driver, linked with them into one file ----
echo "== stoodfast-arb.wasm"
emcc -c -O2 -Wall "-ffile-prefix-map=$HERE=." -isystem "$OUT/include" "$HERE/arb_driver.c" -o "$BUILD/arb_driver.o"
emcc -O2 --no-entry -sSTANDALONE_WASM=1 -sERROR_ON_UNDEFINED_SYMBOLS=1 -sFILESYSTEM=0 -sMALLOC=dlmalloc \
  -sSTACK_SIZE=1MB -sINITIAL_MEMORY=4MB -sALLOW_MEMORY_GROWTH=1 -sMAXIMUM_MEMORY=64MB \
  "$BUILD/arb_driver.o" -L"$OUT/lib" -lflint -lmpfr -lgmp -o "$BUILD/stoodfast-arb.wasm"
cp "$BUILD/stoodfast-arb.wasm" "$HERE/dist/stoodfast-arb.wasm"
echo "built wasm/dist/stoodfast-arb.wasm: $(wc -c < "$HERE/dist/stoodfast-arb.wasm" | tr -d ' ') bytes, SHA-256 $(sha256 "$HERE/dist/stoodfast-arb.wasm")"
echo "check it with: python scripts/check_wasm.py"
