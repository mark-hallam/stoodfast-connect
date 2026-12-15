# The proving engine

`stoodfast-arb.wasm` is Arb (rigorous ball arithmetic, part of [FLINT](https://flintlib.org/)) compiled to WebAssembly
(a compact format for running compiled programs in a browser, Node or a Worker), with a small driver that JavaScript can
call. The hosted connector uses it to prove the digits it shows. The file is under the LGPL, version 3 or later;
[LICENSING.md](LICENSING.md) says what is in it and what that asks of you.

The file is not kept in git. Two ways to have it in `wasm/dist/`:

```text
python scripts/check_wasm.py --fetch      # the published file, from this repository's release page arb-wasm-1
wasm/build.sh                             # build it from source: pinned archives and compiler, checked by SHA-256
python scripts/check_wasm.py              # is it the file recorded in wasm/SHA256SUMS?
```

| File | What it is |
| --- | --- |
| [`versions.env`](versions.env) | the exact FLINT, GMP, MPFR and Emscripten releases, with their SHA-256 |
| [`build.sh`](build.sh) | every step and every compiler flag |
| [`arb_driver.c`](arb_driver.c) | the driver: one call to the library per function, no mathematics of its own |
| [`SHA256SUMS`](SHA256SUMS) | the recorded hash of the result |
| [`release.sh`](release.sh) | puts the file, its complete source and the licence texts into one folder for the release page |

## How it is used

`js/src/arb.ts` (in the npm package `@stoodfast/formulas`, without the engine) is the program that talks to it:

```ts
import { readFileSync } from "node:fs";
import { Library, Prover } from "@stoodfast/formulas";
const engine = new WebAssembly.Module(readFileSync("stoodfast-arb.wasm"));
const library = new Library({ prover: new Prover(engine) });
await library.run("evaluate_formula", { id: "kepler", inputs: { a: "1e308", M: "1.989e30", m: "5.972e24" }, proven: true });
```

The driver's functions, for anyone who wants to replace the engine or use it alone. A value is the address of a complex
ball inside the engine's memory.

- `_initialize()` and `start()` once; `release(0)` empties the pool of values; `set_precision(bits)`.
- `set_fuel(n)`, `get_fuel()`: the work allowed. Each function of FLINT, GMP or MPFR that is entered spends one unit.
  When none is left the engine calls the imported `env.out_of_fuel`, which must throw; the instance is then discarded.
- Making values: `from_int`, `from_double` (the exact binary value), `from_decimal(exp10)` (the whole number written in
  `text_buffer()` times a power of ten), `const_pi`, `const_e`, `const_euler`, `const_catalan`.
- Arithmetic and functions: `add`, `sub`, `mul`, `divide`, `power`, `neg`, and `f_<name>` for each function. Each makes
  the one library call that python-flint makes for the same method.
- Questions (`real_has_zero`, `is_finite`, `off_negative_axis`, ...): yes only when it is certain for the whole ball.
- Reading: `certified(value, digits)` (the digits the ball pins down), `decimal_ball(value, digits)` (midpoint, radius and
  power of ten, as whole numbers), `to_double`, `relative_difference`.
