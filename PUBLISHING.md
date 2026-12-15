# Publishing

The exact commands for each channel, in the order that works. Publishing is done by the coordinator after the owner
confirms each channel: nothing here uploads or deploys by itself. Where a step needs the owner in person, it says so.

**Versions.** The connector code has one version (0.1.5 now): the two npm packages, `stoodfast-mcp` on PyPI, the
hosted connector and `listings/mcp-registry/server.json` all carry it, and a git tag `v0.1.5` marks the commit. The
Python package `stoodfast` also holds a dated copy of the library, so it is released under `0.1.<YYYYMMDD>` (a second
release on the same day is `0.1.<YYYYMMDD>.post1`); the weekly workflow (`.github/workflows/release.yml`) does that
every Monday without anyone's help.

Every command below was checked against the installed tool's own `--help` on the build machine (uv 0.6, twine 6 through
`uvx`, npm 11, hf, gh, wrangler 4.173), except `mcp-publisher`, which is not installed there: its commands are taken
from the tool's source and documentation and are marked.

## 0. Before anything public (every time)

```text
python scripts/sync_spec.py --check
python scripts/check_contract.py https://stoodfast.com     # the live files against openapi/openapi.json; must say PASS
python scripts/build_plugin_files.py --check               # plugin manifests match the listing texts and the version
python scripts/build_icons.py --check                      # PNG icons match the SVG
python scripts/check_readme_samples.py                     # every sample output in the READMEs is what the product prints
python scripts/check_vendor.py --registry                  # the vendored decimal.js is the npm registry's file, by hash
python scripts/leak_scan.py --history
python scripts/check_wasm.py                               # the proving engine is the recorded one (--fetch takes it from the release page; wasm/build.sh builds it)
(cd python && python -m pytest -q)                         # with python-flint installed (pip install -e "python[test]"): the proven-digits tests run too
(cd js && npm install && npm run build && npm test)
(cd worker && npm install && npm test)                     # with the engine in wasm/dist: the hosted proofs are tested too (skipped without it)
(cd mcp-npx && npm test)
npx @redocly/cli lint openapi/openapi.json openapi/openapi-connector.json --config openapi/redocly.yaml
```

All must pass. If `check_contract.py` reports a mismatch, the site's files have changed shape: stop, update
`openapi/build_openapi.py` and the clients to the new shape, and only then release (this is the check that tells a
site change from a connector fault before users meet it). The leak scan checks the files and the whole git history for local paths, personal e-mail addresses,
keys and tokens. A pre-push guard on the publishing machine still applies: if it refuses, fix the content, never
the guard.

Refresh the data that ships inside the packages, so the snapshot is from the day of release (each file is checked
against the site's `manifest.json`; the build stops if one does not match):

```text
python scripts/build_snapshot.py           # about 3 minutes
python scripts/build_fixtures.py           # needs Node; re-cuts the test fixtures from the live site
python openapi/build_openapi.py
(cd python && python -m pytest -q)
python scripts/check_corpus.py             # optional, about 5 minutes: every pure form against its own test values
python scripts/prove_test_values.py --out <folder>     # optional, about 20 minutes on 8 processors: every test value, proven; writes a report
```

## 1. Source repository on GitHub

The repository is `github.com/mark-hallam/stoodfast-connect` (public). A local guard checks every push for private
data; if it refuses, fix the content, never the guard.

```text
git push origin main
```

The tag is made last, when every channel carries the release (step 10).

## 0a. 0.1.5 goes out before the site's new test values

The site is about to publish test values at exact decimal inputs (`test_values_version` 2). Releases before 0.1.5 read
those inputs as float64 numbers and would refuse right answers at high precision. So: release 0.1.5 on PyPI and deploy
it at mcp.stoodfast.com first; then the site switches. 0.1.5 works against both. After the switch, in this repository:

```text
python scripts/build_fixtures.py                      # the fixtures follow the live site; spec/fixtures/float-inputs keeps the old shape under test
python scripts/build_snapshot.py
python scripts/build_proven_reference.py              # needs python-flint
python scripts/check_readme_samples.py --write        # two samples print how closely the test values agree
```

## 1a. The proving engine on its release page: `arb-wasm-1`

Published, and not changed by 0.1.5: nothing to do here for this release except `python scripts/check_wasm.py`.


The hosted connector proves digits with `wasm/dist/stoodfast-arb.wasm` (FLINT, GMP and MPFR, LGPL version 3 or later,
with a small driver). It is not in git. It is published on its own release page **before** the connector that uses it,
together with its complete source and the licence texts: that is what the licence asks of anyone who publishes the file
([wasm/LICENSING.md](wasm/LICENSING.md)). Once for each change of the engine, not for each release of the connector.

```text
wasm/build.sh                                # about 10 minutes the first time; or --fetch when the page already has it
python scripts/check_wasm.py                 # must say "the recorded one": SHA-256 in wasm/SHA256SUMS
wasm/release.sh                              # wasm/release/: the file, three source archives, driver and build script, licences
gh release create arb-wasm-1 wasm/release/* --target main --latest=false \
  --title "Proving engine: Arb (FLINT 3.6.0) for WebAssembly" --notes-file wasm/release/README.txt

# check: a fresh copy from the page is the recorded file
mv wasm/dist wasm/dist.mine && python scripts/check_wasm.py --fetch
```

A push of this tag passes the guard like any other: the tag points at a commit and the files of a release page are not
part of the repository. Keep the page for as long as the connector runs this engine. If the engine is changed: build,
test, `python scripts/check_wasm.py --record`, and use the next number (`arb-wasm-2`) here and in `scripts/check_wasm.py`.

## 2. Python packages on PyPI: `stoodfast`, then `stoodfast-mcp`

`stoodfast` carries the offline copy of the library. That copy (`python/src/stoodfast/data/snapshot.zip`) is not kept
in git: `scripts/build_snapshot.py` builds it from the live site, checking every file against the site's
`manifest.json`, and `scripts/check_wheel.py` refuses a package without it. `stoodfast-mcp` is a thin entry point; it
requires a `stoodfast` release that carries this connector code (`stoodfast[mpmath]>0.1.20261215.post3,<0.2`), so
`stoodfast` goes first.

Two ways to release `stoodfast`:

- **The weekly workflow** (no token anywhere: PyPI trusted publishing). It runs by itself on Mondays; to run it now,
  on GitHub: Actions, "weekly release", Run workflow, tick "publish". It skips a version that is already on PyPI, so
  on a day that already has a release use the manual way below.
- **By hand, with twine** (the PyPI token is in `~/.pypirc`, which twine reads):

```text
VERSION=0.1.$(date -u +%Y%m%d)               # if PyPI already has today's: VERSION=0.1.$(date -u +%Y%m%d).post1
python scripts/set_version.py "$VERSION"     # writes python/pyproject.toml and python/src/stoodfast/__init__.py, nothing else
python scripts/build_snapshot.py             # the copy of the library of that day

rm -rf dist-py && uv build python --out-dir dist-py
uvx twine check dist-py/*
python scripts/check_wheel.py dist-py        # refuses a wheel or source archive without the snapshot
uvx twine upload dist-py/stoodfast-"$VERSION"*
python scripts/set_version.py 0.1.0          # the repository keeps its resting number; the release number is never committed
```

Then `stoodfast-mcp`, only when the connector version changes (now: 0.1.5):

```text
uv build python/stoodfast-mcp --out-dir dist-py
uvx twine check dist-py/stoodfast_mcp-0.1.5*
uvx twine upload dist-py/stoodfast_mcp-0.1.5*
```

Check from a clean machine:

```text
uvx stoodfast-mcp --version                  # stoodfast-mcp 0.1.5 (library package stoodfast 0.1.<date>; library copy: site release <date>)
uvx --from stoodfast stoodfast --version
uvx --from stoodfast stoodfast search "hall factor"
uvx --from stoodfast stoodfast claims --query "abramowitz stegun 26.2.16"
uvx --from "stoodfast[mpmath]" stoodfast eval hall-factor S=0.0001
uvx --from "stoodfast[mpmath]" stoodfast eval faxen-lamm-sedimentation-boundary r=0.06568421052631579 r_m=0.061 s=1e-11 w=7000 D=1e-10 t=20000
uvx --from "stoodfast[mpmath,arb]" stoodfast eval faxen-lamm-sedimentation-boundary r=0.06568421052631579 r_m=0.061 s=1e-11 w=7000 D=1e-10 t=20000 --proven
uvx --from "stoodfast-mcp[arb]" stoodfast-mcp --version      # the MCP server with proven digits (python-flint is an extra, not a requirement)
```

The faxen-lamm lines print a value near 2.8131e-65686175294: a number no double-precision evaluator can hold. With
`--proven` the line "Proven digits: all 30 shown" follows, with the two ends of the enclosure. The `arb` extra
installs python-flint (MIT; its wheels carry FLINT, GMP and MPFR under LGPL-3.0-or-later), which has ready-built
packages for Linux (x86-64, arm64, glibc), macOS and Windows on Python 3.10 and later; elsewhere the package works
without it and says "computed, not proven".

## 3. JavaScript packages on npm: `@stoodfast/formulas`, then `@stoodfast/mcp`

**Needs the owner in person**: the npm account is protected by a security key, so each `npm publish` opens a browser
page that he confirms with the key. Both packages are at 0.1.5; `@stoodfast/mcp` depends on `@stoodfast/formulas`
`^0.1.5`, so the library goes first.

```text
cd js
npm ci
npm run build
npm test
npm publish --access public --dry-run       # shows exactly what would be uploaded
npm publish --access public                 # the owner confirms with his security key

cd ../mcp-npx
npm install                                  # now resolves @stoodfast/formulas 0.1.5 from npm
npm run build
npm publish --access public --dry-run
npm publish --access public                 # the owner confirms again
```

(`npm test` in `mcp-npx` links the local copy of the library first, so it can be run before the library is on npm.)

Check:

```text
npm view @stoodfast/formulas version         # 0.1.5
npx -y @stoodfast/mcp@0.1.5 --version
```

### Older versions on npm (the owner's decision; nothing here has been run)

npm lists `0.0.0-stage` ("Temporary package placeholder for staged publishing") and `0.1.0` of both packages. 0.1.0
answers searches and audit queries more loosely than 0.1.5 and can print a value outside double-precision range as
zero. Two ways to deal with them, after 0.1.5 is published:

```text
# mark them, so that anyone installing them is told to move on (can be undone with an empty message):
npm deprecate "@stoodfast/mcp@0.0.0-stage" "Not a release. Use @stoodfast/mcp@latest."
npm deprecate "@stoodfast/formulas@0.0.0-stage" "Not a release. Use @stoodfast/formulas@latest."
npm deprecate "@stoodfast/mcp@0.1.0" "Superseded by 0.1.5: stricter search, and values outside double-precision range are refused, not shown as zero."
npm deprecate "@stoodfast/formulas@0.1.0" "Superseded by 0.1.5: stricter search, and values outside double-precision range are refused, not shown as zero."

# or remove them. npm allows this only within 72 hours of publishing and when nothing depends on the version;
# a removed version number can never be used again. The package that depends on the other goes first:
npm unpublish "@stoodfast/mcp@0.0.0-stage"
npm unpublish "@stoodfast/mcp@0.1.0"
npm unpublish "@stoodfast/formulas@0.0.0-stage"
npm unpublish "@stoodfast/formulas@0.1.0"
```

Both need the security key. npm shows the e-mail address of the account that publishes on every version's public
record; if that address should not be public, change the account's address before publishing 0.1.5.

## 4. Hosted connector on Cloudflare Workers (free plan, `https://mcp.stoodfast.com`)

Steps, limits and measured processor time are in [HOSTING.md](HOSTING.md). The Worker is served on the custom domain
named in `worker/wrangler.toml`; the account's `workers.dev` address is off.

```text
cd worker
npm ci
npx wrangler whoami
npx wrangler deploy                          # checks the proving engine first, then serves https://mcp.stoodfast.com

ADDRESS=https://mcp.stoodfast.com
curl "$ADDRESS/health"                                             # "version":"0.1.5", "calculators":{"proven":"on","decimal":"on","double":"on"}
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' "http://mcp.stoodfast.com/health"     # 308 https://mcp.stoodfast.com/health
curl -sI "$ADDRESS/health" | grep -i strict-transport-security
curl "$ADDRESS/v1/get_claims?query=abramowitz+stegun+7.1.26"        # no results, near_matches only
curl "$ADDRESS/v1/get_formula?id=index"                             # not_found, at once
curl "$ADDRESS/v1/evaluate_formula?id=kepler&inputs.a=1e308&inputs.M=1.989e30&inputs.m=5.972e24&proven=true"   # 5.45329463810406558087522012382e+452, "proven digits", with the enclosure
curl "$ADDRESS/v1/evaluate_formula?id=faxen-lamm-sedimentation-boundary&inputs.r=0.06568421052631579&inputs.r_m=0.061&inputs.s=1e-11&inputs.w=7000&inputs.D=1e-10&inputs.t=20000"   # 2.81310862922884695416475840295e-65686175294, "proven digits"
curl "$ADDRESS/v1/evaluate_formula?id=harmonic-oscillator-vibrational-heat-capacity&inputs.T=300&inputs.Theta_v=2000&digits=12"   # "computed, not proven": an infinite sum
curl "$ADDRESS/v1/evaluate_formula?id=debye-heat-capacity&inputs.T=300&inputs.Theta=400&proven=true"   # refused: an integral
python test/live_mcp_client.py "$ADDRESS/mcp"
```

If proofs misbehave, switch them off without a release: set `PROVEN_CALCULATOR = "off"` in `worker/wrangler.toml` and
deploy, or change the variable in the Cloudflare dashboard (Workers, the Worker, Settings, Variables). Results are then
computed as in 0.1.3, and `/health` says `"proven":"off"`.

To take it down again: `npx wrangler delete` in `worker/`.

## 5. Files for the site (stoodfast.com)

Ready to copy in [`site-files/`](site-files/), with where each goes in [`site-files/README.md`](site-files/README.md).
With `SITE` set to the site's output folder:

```text
cp -R site-files/openapi.json site-files/icons site-files/privacy "$SITE"/         # any time
python scripts/check_contract.py "$SITE"                                           # the build's files against the contract
cp -R site-files/.well-known "$SITE"/                                              # only after step 4 set the real address
```

Then rebuild and publish the site in its own repository. Check that `https://stoodfast.com/openapi.json` and
`https://stoodfast.com/.well-known/mcp.json` answer (a folder that starts with a dot needs `.nojekyll` at the site
root on GitHub Pages).

## 6. MCP registries

Official MCP Registry. The manifest is `listings/mcp-registry/server.json` (valid against the registry's 2025-12-11
schema); its name `com.stoodfast/formulas` is tied to the domain, so the publisher proves control of stoodfast.com.
Do this after steps 2, 3 and 4: the manifest names the PyPI package, the npm package and the hosted address, and
the registry checks each package for its ownership marker (the line `mcp-name: com.stoodfast/formulas` in the PyPI
package's README, and `"mcpName"` in the npm package's `package.json`; both are in place).

`mcp-publisher` is not installed on the build machine, so these commands were not run; they follow the tool's source
(`mcp-publisher init | login <method> | publish [server.json] | validate | logout`) and the registry's
authentication guide. Run `mcp-publisher --help` first.

```text
brew install mcp-publisher
brew install openssl@3                                      # macOS's own openssl cannot make this key type

# a key pair, and the proof file that goes on the site (the registry's "HTTP authentication": no DNS change)
/opt/homebrew/opt/openssl@3/bin/openssl genpkey -algorithm Ed25519 -out key.pem
PUBLIC_KEY="$(/opt/homebrew/opt/openssl@3/bin/openssl pkey -in key.pem -pubout -outform DER | tail -c 32 | base64)"
echo "v=MCPv1; k=ed25519; p=${PUBLIC_KEY}" > mcp-registry-auth
```

Publish `mcp-registry-auth` on the site as `https://stoodfast.com/.well-known/mcp-registry-auth` (plain text, no
redirect). `key.pem` is a secret: keep it out of every repository. Then, following the registry's guide for turning
`key.pem` into the value `login` takes (https://modelcontextprotocol.io/registry/authentication):

```text
mcp-publisher validate listings/mcp-registry/server.json
mcp-publisher login http --domain stoodfast.com --private-key "<the key value from the guide>"
mcp-publisher publish listings/mcp-registry/server.json
```

Other directories take a web form each; use the text in `listings/descriptions.md`: Smithery, Glama, PulseMCP, and
the MCP server list of VS Code. Directories that read a manifest from this repository are in step 9.

## 7. Dataset on Hugging Face: `stoodfast/formulas`

```text
uv venv .venv-data && uv pip install --python .venv-data/bin/python pyarrow
.venv-data/bin/python dataset/build_dataset.py          # reads the live site; writes dataset/out/stoodfast-formulas-<version>/
(cd dataset/out/stoodfast-formulas-<version> && shasum -a 256 -c SHA256SUMS)

hf auth whoami
hf repo create stoodfast/formulas --repo-type dataset
hf upload stoodfast/formulas dataset/out/stoodfast-formulas-<version> . --repo-type dataset \
  --commit-message "Stoodfast formulas <version>"
```

The folder holds the card (`README.md`, with `license: cc-by-4.0`), the Parquet and JSON Lines files, the licence
note and the manifest. A built example of the card and manifest is in `dataset/example/`.

## 8. Archive with a DOI on Zenodo

A Zenodo account is the one still to be created (an ORCID for the creator entry is useful).

```text
cd dataset/out && zip -r stoodfast-formulas-<version>.zip stoodfast-formulas-<version>
```

On zenodo.org: New upload, add the zip, and fill the form from
`dataset/out/stoodfast-formulas-<version>/.zenodo.json` (title, description, creator, licence CC BY 4.0, keywords,
version). Publishing there is permanent: a published record cannot be deleted, only followed by a new version.
Then put the DOI into the dataset card, the Hugging Face page and the site.

## 9. Assistant directories: Claude, ChatGPT, Gemini, Cursor, Antigravity

After step 4 (they test the live address) and step 5 (they ask for the privacy page's address). Text for each form
is in `listings/claude/listing.md`, `listings/chatgpt/listing.md` and `listings/gemini/listing.md`; descriptions,
prompts and icons (SVG, and PNG at 400, 512 with clear space, and 1024 pixels) are beside them. The owner reads and
approves the privacy statement first (`site-files/privacy/index.html`, the same text as `listings/privacy.md`).

Directories that read a manifest (all written by `python scripts/build_plugin_files.py`; the format each one
documents is cited in `listings/README.md`):

| Directory | What it reads | The step that lists it |
| --- | --- | --- |
| Gemini CLI extensions gallery | `gemini-extension.json` at the top of this repository | Add the GitHub topic `gemini-cli-extension` to the repository (About, Topics). A crawler lists it within a day or two. |
| Cursor marketplace | `plugin.json` and `mcp.json` at the top of this repository (Agent Plugins 1.0.0) | Submit the repository link on the marketplace's publish page. |
| Antigravity Marketplace | the folder `listings/antigravity/plugin/` | `agy plugin validate --strict listings/antigravity/plugin`, then the partner intake form named on Antigravity's build page. |
| ChatGPT | a ZIP built from `plugin.json`, `mcp.json` and the icons | Needs a support page, a terms page and a category first; then the command below, and upload the ZIP in the plugin portal. |

```text
python scripts/build_plugin_files.py --chatgpt-zip stoodfast-chatgpt.zip \
  --category "<the category title chosen in the dashboard>" \
  --support-url https://stoodfast.com/support/ --terms-url https://stoodfast.com/terms/
```

The command refuses to build until all three are given, so a package with a placeholder in it cannot be uploaded.
The two addresses are examples of where those pages could live; they are the owner's to create.

## 10. Tag the release

When PyPI, npm and the hosted connector all carry the release, and the registry manifest names it:

```text
git tag -a v0.1.5 -m "stoodfast-connect 0.1.5"
git push origin v0.1.5
```

## What still needs the owner

| Item | What |
| --- | --- |
| Each channel | His confirmation before the coordinator publishes it |
| GitHub repository | Name; public |
| Privacy statement | Read and approve before it goes on the site and into listings |
| MCP Registry | Agree to publish the proof file on the site; keep the private key |
| Gemini CLI gallery | Add the topic `gemini-cli-extension` to the repository |
| ChatGPT | A support page and a terms page on the site; the category; identity verification; the review video |
| Cursor, Antigravity | Sign in and submit (the repository link; the intake form) |
| Zenodo | Create the account; decide whether to archive the data, the code or both |

## Next steps after the first release

- **Release automation**: GitHub Actions that test, build, publish with trusted publishing and rebuild the snapshot
  and the dataset on each site release. The commands above are the manual equivalent.
- **Signed releases** (Sigstore) and a `CITATION.cff` carrying the DOI, once Zenodo has issued it.
- **The contract check in the site's build**: `scripts/check_contract.py` run on the site's output folder before each
  publish (see `site-files/README.md`), so a change of shape is caught on the site's side first.
