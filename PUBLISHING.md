# Publishing

Nothing in this repository has been published, uploaded or deployed. This file gives the exact commands for each
channel, in the order that works, and marks what needs an account or a decision from the owner.

Legend: **Account** = the owner signs in or creates an account himself. **Decision** = a choice only the owner can make.

## 0. Before anything public (every time)

```text
python scripts/sync_spec.py --check
python scripts/leak_scan.py --history
(cd python && python -m pytest -q)
(cd js && npm test)
(cd worker && npm test)
npx @redocly/cli lint openapi/openapi.json openapi/openapi-connector.json --config openapi/redocly.yaml
```

All must pass. The leak scan checks the files and the whole git history for local paths, personal e-mail
addresses, keys and tokens. A pre-push guard on the publishing machine still applies: if it refuses, fix the
content, never the guard.

Refresh the data that ships inside the packages, so the snapshot is from the day of release:

```text
python scripts/build_snapshot.py
python scripts/build_fixtures.py
python scripts/check_corpus.py        # optional, a few minutes: every pure form against its own test values
(cd python && python -m pytest -q)
```

## 1. Source repository on GitHub. Account, Decision

Decision: the repository name and that it is public. The files assume `github.com/mark-hallam/stoodfast-connect`
(it appears in `listings/mcp-registry/server.json`); change it there if another name is chosen.

```text
gh repo create mark-hallam/stoodfast-connect --public --source . --remote origin \
  --description "Use the Stoodfast formula library from any AI agent or program: Python, command line, MCP, TypeScript, OpenAPI."
git push -u origin main
```

Then add the repository address to `python/pyproject.toml`, `python/stoodfast-mcp/pyproject.toml` (`[project.urls]`
`Repository = ...`) and `js/package.json` (`"repository"`), commit, and tag the release:

```text
git tag -a v0.1.0 -m "stoodfast-connect 0.1.0"
git push origin v0.1.0
```

## 2. Python packages on PyPI: `stoodfast`, then `stoodfast-mcp`. Account

Both names were free when checked. `stoodfast-mcp` depends on `stoodfast==0.1.0`, so publish `stoodfast` first.

```text
python -m pip install --upgrade build twine

cd python
python -m build                      # writes dist/stoodfast-0.1.0-py3-none-any.whl and the .tar.gz
python -m twine check dist/*
python -m twine upload dist/*        # asks for a PyPI API token (user name: __token__)

cd stoodfast-mcp
python -m build
python -m twine check dist/*
python -m twine upload dist/*
```

Check from a clean machine:

```text
uvx stoodfast-mcp --version
uvx --from stoodfast stoodfast search "hall factor"
pip install "stoodfast[mpmath]" && stoodfast eval hall-factor S=0.0001
```

Better long term than a token typed by hand: PyPI "trusted publishing" from a GitHub Actions release job
(no secret stored anywhere). Set it up in the PyPI project settings after the first upload.

## 3. JavaScript package on npm: `@stoodfast/formulas`. Account

The owner creates the npm account and the `stoodfast` organisation (the `@stoodfast` scope) first.

```text
cd js
npm install
npm run build
npm test
npm login
npm publish --access public
```

Check: `npm view @stoodfast/formulas version`, and in a scratch folder
`npm install @stoodfast/formulas && node -e "import('@stoodfast/formulas').then(m => m.accuracy('hall-factor')).then(r => console.log(r.data.quote))"`.

`@stoodfast/mcp` (a stdio server started with `npx`) is reserved by name but not built here: the stdio server is
the Python one (`uvx stoodfast-mcp`), and the hosted one covers clients without Python. See "Not done" below.

## 4. Hosted connector on Cloudflare Workers. Account, Decision

Decisions: free or paid plan, and the public address (`mcp.stoodfast.com` needs the domain's DNS on Cloudflare).
Steps, costs and the alternatives are in [HOSTING.md](HOSTING.md). In short:

```text
cd worker
npm install
npx wrangler login
npx wrangler deploy
python test/live_mcp_client.py https://<the address wrangler printed>/mcp
```

## 5. Files for the site (stoodfast.com). Decision

These are served from the site itself, so they go into the site's own build, not from here:

| File here | Address on the site | Why |
| --- | --- | --- |
| `openapi/openapi.json` | `https://stoodfast.com/openapi.json` | Describes the static JSON API for OpenAPI clients |
| `listings/well-known/mcp.json` | `https://stoodfast.com/.well-known/mcp.json` | Lets a client discover the connector from the bare domain |
| `listings/well-known/mcp/server-card.json` | `https://stoodfast.com/.well-known/mcp/server-card.json` | The same card at the other address in use |
| `listings/icons/stoodfast.svg` | `https://stoodfast.com/icons/stoodfast.svg` | The registry manifest points here for the icon |
| `listings/privacy.md` (as a page) | for example `https://stoodfast.com/privacy/` | Directories ask for a privacy policy address |

GitHub Pages skips folders that start with a dot unless the site has a `.nojekyll` file at its root (or lists the
folder under `include` in its Jekyll settings). Add a line for the connector to `llms.txt` once it is live.
Publish the server card only after step 4, so that it never points at an address that does not answer.

## 6. MCP registries. Account

Official MCP Registry (manifest: `listings/mcp-registry/server.json`, valid against the registry's 2025-12-11
schema). The name `com.stoodfast/formulas` is tied to the domain, so the publisher proves control of
stoodfast.com (a DNS record, or a file served from the site). Do this after steps 2 and 4, because the manifest
names the PyPI package and the hosted address.

```text
brew install mcp-publisher            # or download it from the registry's releases page
cd listings/mcp-registry
mcp-publisher login dns --domain stoodfast.com     # follow its instructions to add the DNS record; or: login http
mcp-publisher publish
```

The tool's sub-commands have changed between releases: run `mcp-publisher --help` first and follow what it lists.

The registry checks that the PyPI package belongs to this server: it looks for the line
`mcp-name: com.stoodfast/formulas` in the package's README. That line is already in `python/stoodfast-mcp/README.md`.

Other directories take a web form each; use the text in `listings/descriptions.md`: Smithery, Glama, PulseMCP,
and the MCP server lists of Cursor and VS Code.

## 7. Dataset on Hugging Face: `stoodfast/formulas`. Account

The owner creates the Hugging Face account and the `stoodfast` organisation.

```text
python -m venv .venv-data && . .venv-data/bin/activate
pip install pyarrow huggingface_hub
python dataset/build_dataset.py               # reads the live site; writes dataset/out/stoodfast-formulas-<version>/
(cd dataset/out/stoodfast-formulas-<version> && shasum -a 256 -c SHA256SUMS)

huggingface-cli login
huggingface-cli repo create formulas --type dataset --organization stoodfast
huggingface-cli upload stoodfast/formulas dataset/out/stoodfast-formulas-<version> . --repo-type dataset \
  --commit-message "Stoodfast formulas <version>"
```

(Newer versions of the tool are called `hf`; `huggingface-cli --help` shows the current spelling of these commands.)

The card (`README.md`, with `license: cc-by-4.0`), the Parquet and JSON Lines files, the licence note and the
manifest are all in that folder. A built example of the card and manifest is in `dataset/example/`.

## 8. Archive with a DOI on Zenodo. Account

```text
cd dataset/out
zip -r stoodfast-formulas-<version>.zip stoodfast-formulas-<version>
```

On zenodo.org: New upload, add the zip, and fill the form from `dataset/out/stoodfast-formulas-<version>/.zenodo.json`
(title, description, creator, licence CC BY 4.0, keywords, version). Publish to receive the DOI. Add an ORCID to
the creator entry if the owner has one. Then put the DOI into the dataset card, the Hugging Face page and the site.

Alternative: switch on Zenodo's GitHub integration for the repository; each GitHub release is then archived
automatically. For that, copy `.zenodo.json` to the repository root and adjust `upload_type` to `software` if the
archive is of the code rather than the data.

## 9. Assistant directories: Claude, ChatGPT, Gemini. Account, Decision

After step 4 (they test the live address). Text for each form is in `listings/claude/listing.md`,
`listings/chatgpt/listing.md` and `listings/gemini/listing.md`; descriptions, prompts, privacy statement and icons
are beside them. Decision: the owner reads and approves `listings/privacy.md` before it is published under his name.

## What needs the owner, in one list

| Item | Account | Decision |
| --- | --- | --- |
| GitHub repository | GitHub (existing) | Name; public |
| PyPI `stoodfast`, `stoodfast-mcp` | PyPI | none |
| npm `@stoodfast/formulas` | npm, and the `stoodfast` organisation | none |
| Cloudflare Worker | Cloudflare | Free or paid plan; `mcp.stoodfast.com` (DNS to Cloudflare) or the `workers.dev` address |
| Site files (`/openapi.json`, `/.well-known/mcp.json`, icon, privacy page) | none | That the site carries them; where the privacy page lives |
| MCP Registry | GitHub or DNS proof of the domain | none |
| Hugging Face dataset | Hugging Face, and the `stoodfast` organisation | none |
| Zenodo | Zenodo (an ORCID is useful) | Archive the data, the code, or both |
| Claude, ChatGPT and Gemini listings | each maker's developer account | Approve the privacy statement |

## Not done here

- **`@stoodfast/mcp`**, a stdio server for `npx`. The TypeScript MCP handler exists and is tested
  (`js/src/mcp.ts`); it needs a 30-line stdin/stdout wrapper and a second npm package. It was left out because the
  TypeScript evaluator is float64 and answers about nine in ten of the library's forms, while `uvx stoodfast-mcp`
  answers nearly all of them at any precision: one stdio server that is right is better than two that differ.
- **Release automation** (GitHub Actions that test, build, publish with trusted publishing and rebuild the dataset
  on each site release). The commands above are the manual equivalent.
- **Signed releases** (Sigstore) and a `CITATION.cff` with a DOI: do these when the Zenodo DOI exists.
