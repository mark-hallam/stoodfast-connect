# Files for the site

Ready to copy into the output of the stoodfast.com build (the folder that is published). Paths below are relative
to that output folder, so the left column maps one to one onto the right.

| Copy this | To (under the site output) | Served at | Why |
| --- | --- | --- | --- |
| `openapi.json` | `openapi.json` | `https://stoodfast.com/openapi.json` | OpenAPI 3.1 description of the site's static JSON, for OpenAPI clients and tool builders |
| `.well-known/mcp.json` | `.well-known/mcp.json` | `https://stoodfast.com/.well-known/mcp.json` | Server card: lets a client that knows only the domain find the connector |
| `.well-known/mcp/server-card.json` | `.well-known/mcp/server-card.json` | `https://stoodfast.com/.well-known/mcp/server-card.json` | The same card at the other address in use |
| `icons/stoodfast.svg` | `icons/stoodfast.svg` | `https://stoodfast.com/icons/stoodfast.svg` | The icon the registry manifest points to |
| `icons/stoodfast-dark.svg`, `icons/stoodfast-mono.svg` | `icons/` | `https://stoodfast.com/icons/...` | Dark and single-colour versions for directories that ask |
| `privacy/index.html` | `privacy/index.html` | `https://stoodfast.com/privacy/` | The privacy statement directories ask for (same text as `listings/privacy.md`) |

One command, from this repository, with `SITE` set to the site's output folder:

```text
cp -R site-files/openapi.json site-files/.well-known site-files/icons site-files/privacy "$SITE"/
```

## Before copying

1. **The server card carries a placeholder address**:
   `https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev`. It is in capitals so it cannot be mistaken for a
   working address. After the Worker is deployed, set the real one everywhere with one command, then copy:

   ```text
   python scripts/set_connector_url.py https://stoodfast-connector.<the subdomain wrangler printed>.workers.dev
   ```

   Do not publish `.well-known/mcp.json` with the placeholder in it: leave that folder out until the address is set.
   `openapi.json`, the icons and the privacy page do not depend on the address and can go up at once.
2. **Folders that start with a dot.** GitHub Pages publishes `.well-known/` only when the site output has a
   `.nojekyll` file at its root (or the folder is listed under `include` in the Jekyll settings). Check that
   `https://stoodfast.com/.well-known/mcp.json` answers after the first publish.
3. **The site's integrity manifest.** `manifest.json` lists every data file with its SHA-256, and the clients treat a
   file that is not listed there as not served. Add `openapi.json` and `.well-known/mcp.json` to the manifest if the
   build lists files by hand; nothing in this repository reads them through the manifest, so it is for
   completeness.
4. **Link them.** Add to `llms.txt` and to `stoodfast.json` (`resources`): `"openapi": "openapi.json"` and
   `"mcp_server_card": ".well-known/mcp.json"`, and a line for the connector's address once it is live.
5. **The privacy statement** is published under the owner's name: he reads and approves `privacy/index.html` first.

## Keeping them current

These files are generated or copied by this repository's scripts; do not edit them here by hand.

| File | Made by |
| --- | --- |
| `openapi.json` | `python openapi/build_openapi.py` (same bytes as `openapi/openapi.json`) |
| `.well-known/*` | `python scripts/set_connector_url.py <address>` |
| `icons/*` | copies of `listings/icons/*` |
| `privacy/index.html` | written by hand from `listings/privacy.md`: change both together |

## Checking the site's files against the contract

`openapi.json` is the contract for every JSON file the clients read: the formula records, the catalogue, the small
index files, the claims index with its parts, the audit word index and every audit. One script checks real files
against it, and what a schema cannot say (a split file's parts hold what the file says, every audit the index names
exists and agrees with its entry, an absolute error is never written as a percent, the manifest's hashes match):

```text
python scripts/check_contract.py "$SITE"                     # the build's output folder, before publishing
python scripts/check_contract.py https://stoodfast.com       # the live site
```

It needs only the Python standard library (3.9 or later) and exits 1 on any mismatch, naming the file and the field.
To run it from the site's own build, copy `scripts/check_contract.py` and `openapi.json` beside each other there
(or pass `--openapi <file>`). When the site changes the shape of a file on purpose, change
`openapi/build_openapi.py` here first, so the contract, the clients and the check move together. All 1,413 formula
records, the 142 audits and every index file of the 14 December 2026 release pass.
