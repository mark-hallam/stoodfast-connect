# Licensing of the proving engine (`stoodfast-arb.wasm`)

The hosted calculator proves digits with Arb, the ball-arithmetic part of FLINT. FLINT and the two libraries it rests
on are free software under the GNU Lesser General Public License (LGPL). The rest of this repository is under the
Apache License 2.0. This page says what the LGPL asks of anyone who passes the compiled engine on, and how this
repository meets it. It is a careful reading by the maintainers, not legal advice.

**Conclusion: the engine can be used and published with everything the LGPL asks for, and it changes nothing about
the licence of the rest of the repository.** The engine is one separate file, anyone can rebuild or replace it, its
complete source is published beside it, and no npm or PyPI package of this project contains it.

## What is inside the file

| Part | Version | Licence | Where its source is |
| --- | --- | --- | --- |
| FLINT (contains Arb) | 3.6.0 | LGPL, version 3 or later | https://github.com/flintlib/flint/releases/tag/v3.6.0 |
| GMP | 6.3.0 | LGPL version 3 or later, or GPL version 2 or later (used here under the LGPL) | https://gmplib.org/ , https://ftp.gnu.org/gnu/gmp/ |
| MPFR | 4.2.2 | LGPL, version 3 or later | https://www.mpfr.org/ , https://ftp.gnu.org/gnu/mpfr/ |
| `arb_driver.c` (the small program that offers Arb's functions to JavaScript) | this repository | Apache-2.0 | [`arb_driver.c`](arb_driver.c) |
| Parts of the C run-time library that the compiler adds (musl, compiler-rt, dlmalloc, Emscripten) | Emscripten 7.0.5 | MIT, Apache-2.0 with the LLVM exception, public domain | https://github.com/emscripten-core/emscripten/tree/7.0.5/system/lib |

How this was checked: the licence statement in each library's own README and source files, in the exact archives the
build uses. The archives are pinned by SHA-256 in [`versions.env`](versions.env). The libraries are compiled unchanged,
with no patch. One FLINT file (`src/bernoulli/mod_p_harvey.c`) began as a BSD-licensed program and keeps that notice; it is
reproduced in [`licenses/OTHER-NOTICES.txt`](licenses/OTHER-NOTICES.txt).

## When the LGPL's conditions apply

- **Running the engine on a server is not passing it on.** The GPL version 3, which the LGPL builds on, says that
  interaction with a user through a computer network, with no transfer of a copy, is not "conveying" (section 0). The
  Free Software Foundation's answers say the same (question "UnreleasedMods"). Visitors of `mcp.stoodfast.com` receive
  numbers, never the file.
- **Handing the file to the hosting company** so that it runs it for us is treated separately in section 2 of the GPL.
  We do not rely on that exception: the conditions below are met in any case.
- **Publishing the file for download is conveying**, and then every condition below applies. So the repository is
  arranged as if every copy were conveyed.

## What is asked, and how it is met

The compiled file joins the libraries (the "Library") with our driver (the "Application"). The LGPL calls that a
"Combined Work" (section 4).

| What the licence asks | How it is met here |
| --- | --- |
| A prominent notice that the Library is used and is covered by the LGPL (section 4a) | This page, [`NOTICE`](../NOTICE), the README, the release notes of the file, and the `engine` line of every proven result, which names FLINT |
| A copy of the GPL and of the LGPL (4b) | [`licenses/GPL-3.0.txt`](licenses/GPL-3.0.txt) and [`licenses/LGPL-3.0.txt`](licenses/LGPL-3.0.txt), also attached to the release that carries the file |
| Copyright notices shown by the program, if it shows any (4c) | It shows none |
| The source of the Library, and our part in a form that lets anyone join it with a changed Library (4d, option 0) | The three source archives are attached to the same release as the file. Our part is published as source: the driver, the build script with every flag, and the pinned versions. [`build.sh`](build.sh) accepts changed sources (next section) |
| Information needed to install a changed version (4e), only where the GPL would ask for it: devices sold with software inside | Does not apply: there is no device. The steps are given anyway |
| No terms that forbid changing the Library or studying the result to debug such changes (section 4, first sentence) | There are none. Apache-2.0 allows both |
| Source kept available as long as the file is (GPL section 6d) | The archives sit beside the file on the same release page, so they come and go together |

## Replacing the library

The Worker loads the engine from one file, `wasm/dist/stoodfast-arb.wasm`, through the plain function list in
[`README.md`](README.md). Nothing else in the repository contains any of it. To use your own FLINT, GMP or MPFR:

```text
FLINT_SRC=/path/to/your/flint  wasm/build.sh        # also GMP_SRC, MPFR_SRC: a folder used in place of the pinned archive
python scripts/check_wasm.py --allow-changed        # says that the file is not the published one, and tests it
cd worker && ARB_WASM=changed npx wrangler deploy   # your own Worker, with your engine
```

The hash check guards our own releases against a wrong file. It is not a lock: the switch above turns it off.

## Where the compiled file is, and is not

- **Not in this git repository.** The file is built in the release step or taken from this repository's release page,
  and is used only when its SHA-256 equals the one recorded in [`SHA256SUMS`](SHA256SUMS).
- **On the release page** `arb-wasm-1`, together with the three source archives, the driver, the build script and all
  licence texts.
- **In the Worker** at `mcp.stoodfast.com`.
- **Not in the npm packages** `@stoodfast/formulas` and `@stoodfast/mcp`. The TypeScript that talks to the engine
  (`js/src/arb.ts`, Apache-2.0) is there; it contains no LGPL code and proves nothing until someone gives it an engine.
  A test fails if a `.wasm` file ever enters either package.
- **Not in the Python packages.** Their optional extra `arb` installs python-flint from PyPI, which carries its own copy
  of the same libraries under the same licence.

## Sources

- LGPL version 3: https://www.gnu.org/licenses/lgpl-3.0.html (sections 0, 3, 4, 5); GPL version 3:
  https://www.gnu.org/licenses/gpl-3.0.html (sections 0, 2, 6)
- The Free Software Foundation's questions and answers: https://www.gnu.org/licenses/gpl-faq.html
  (`#LGPLStaticVsDynamic`, `#UnreleasedMods`, `#NoDistributionRequirements`, `#SourceAndBinaryOnDifferentSites`)
- Apache-2.0 code may be joined with GPL version 3 and LGPL version 3 code: https://www.apache.org/licenses/GPL-compatibility.html
- FLINT: `README.md`, `COPYING.LESSER` in the 3.6.0 archive. GMP: `README`, `COPYING.LESSERv3` in the 6.3.0 archive.
  MPFR: `README`, `COPYING.LESSER` in the 4.2.2 archive.
