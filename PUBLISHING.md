# Publishing

The exact commands for each channel, in the order that works. Publishing is done by the coordinator after the owner
confirms each channel: nothing here uploads or deploys by itself. The accounts exist (PyPI token, npm signed in with
the `stoodfast` organisation, Hugging Face signed in with the `stoodfast` organisation, Cloudflare signed in through
wrangler).

Every command below was checked against the installed tool's own `--help` on the build machine (uv 0.6, twine 6 through
`uvx`, npm 11, hf, gh, wrangler 4.173), except `mcp-publisher`, which is not installed there: its commands are taken
from the tool's source and documentation and are marked.

## 0. Before anything public (every time)

```text
python scripts/sync_spec.py --check
python scripts/check_contract.py https://stoodfast.com     # the live files against openapi/openapi.json; must say PASS
python scripts/build_plugin_files.py --check               # plugin manifests match the listing texts and the version
python scripts/build_icons.py --check                      # PNG icons match the SVG
python scripts/leak_scan.py --history
(cd python && python -m pytest -q)
(cd js && npm install && npm run build && npm test)
(cd worker && npm install && npm test)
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
```

## 1. Source repository on GitHub

Decision for the owner: the name and that it is public. The files assume `github.com/mark-hallam/stoodfast-connect`
(it is in `listings/mcp-registry/server.json`).

```text
gh repo create mark-hallam/stoodfast-connect --public --source . --remote origin \
  --description "Use the Stoodfast formula library from any AI agent or program: Python, command line, MCP, TypeScript, OpenAPI."
git push -u origin main
git tag -a v0.1.1 -m "stoodfast-connect 0.1.1"
git push origin v0.1.1
```

Then add the repository address to `python/pyproject.toml` and `python/stoodfast-mcp/pyproject.toml`
(`[project.urls]`: `Repository = "https://github.com/mark-hallam/stoodfast-connect"`) and to `js/package.json` and
`mcp-npx/package.json` (`"repository": {"type": "git", "url": "git+https://github.com/mark-hallam/stoodfast-connect.git"}`),
and commit, before building the packages.

## 2. Python packages on PyPI: `stoodfast`, then `stoodfast-mcp`

`stoodfast` carries the data snapshot, so it is released whenever the site's data changes, under a dated version
that the release sets and nobody edits by hand: `0.1.<YYYYMMDD>`. `stoodfast-mcp` is a thin entry point that accepts
any of them (`stoodfast[mpmath]>=0.1.1,<0.2`), so it is released only when it changes itself (now: 0.1.1).
`stoodfast` goes first.

```text
VERSION=0.1.$(date -u +%Y%m%d)
python scripts/set_version.py "$VERSION"     # writes python/pyproject.toml and python/src/stoodfast/__init__.py, nothing else
python scripts/build_snapshot.py             # the snapshot of that day (see step 0)

rm -rf dist-py && uv build python --out-dir dist-py
uv build python/stoodfast-mcp --out-dir dist-py
uvx twine check dist-py/*
python scripts/check_wheel.py dist-py        # refuses a wheel or source archive without the snapshot

uv publish --token "$PYPI_TOKEN" dist-py/stoodfast-"$VERSION"*
uv publish --token "$PYPI_TOKEN" dist-py/stoodfast_mcp-0.1.1*      # only when stoodfast-mcp itself has a new version
```

A weekly job runs the first block and the `stoodfast` upload; it does not need to commit the version it set.

`uv publish` reads the token from `--token` or from the environment variable `UV_PUBLISH_TOKEN`; it does not read
`~/.pypirc`. If the token is stored in `~/.pypirc` instead, use twine, which does:

```text
uvx twine upload dist-py/stoodfast-"$VERSION"*
uvx twine upload dist-py/stoodfast_mcp-0.1.1*
```

Check from a clean machine:

```text
uvx stoodfast-mcp --version                  # names the stoodfast version and the site release of its snapshot
uvx --from stoodfast stoodfast --version
uvx --from stoodfast stoodfast search "hall factor"
uvx --from stoodfast stoodfast claims --query "abramowitz stegun 26.2.16"
uvx --from "stoodfast[mpmath]" stoodfast eval hall-factor S=0.0001
```

Long term, better than a token: PyPI "trusted publishing" from a GitHub Actions release job (no secret stored
anywhere; `uv publish --trusted-publishing always`). Set it up in the PyPI project settings after the first upload.

## 3. JavaScript packages on npm: `@stoodfast/formulas`, then `@stoodfast/mcp`

Both are at 0.1.1. `@stoodfast/mcp` depends on `@stoodfast/formulas` `^0.1.1`, so the library goes first.

```text
cd js
npm install
npm run build
npm test
npm publish --access public --dry-run       # shows exactly what would be uploaded
npm publish --access public

cd ../mcp-npx
npm install                                  # now resolves @stoodfast/formulas from npm
npm run build
npm publish --access public --dry-run
npm publish --access public
```

(Before `@stoodfast/formulas` is on npm, `mcp-npx` is tested against the local copy: `npm test` there runs
`npm run link-local` first.)

Check:

```text
npm view @stoodfast/formulas version
npx -y @stoodfast/mcp --version
```

## 4. Hosted connector on Cloudflare Workers (free plan, `https://mcp.stoodfast.com`)

Steps, limits and measured processor time are in [HOSTING.md](HOSTING.md).

```text
cd worker
npm install
npx wrangler whoami
npx wrangler deploy                          # serves https://mcp.stoodfast.com (custom domain in wrangler.toml)

ADDRESS=https://mcp.stoodfast.com
curl "$ADDRESS/health"
curl "$ADDRESS/v1/get_claims?query=abramowitz"                    # 30 audits
curl "$ADDRESS/v1/search_formulas?query=Black-Scholes+option+price"   # an empty result with a plain note
python test/live_mcp_client.py "$ADDRESS/mcp"
cd .. && python scripts/set_connector_url.py "$ADDRESS" && git commit -am "Connector address"
```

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
