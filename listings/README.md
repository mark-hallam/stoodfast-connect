# Connector listing materials

Everything a directory or registry asks for when the Stoodfast connector is listed. These are the files to submit;
submitting them is the owner's step (see `../PUBLISHING.md`).

| File | Use |
| --- | --- |
| `descriptions.md` | Name, tagline, short and long descriptions, categories, keywords, tool list |
| `example-prompts.md` | Example prompts for listings and for reviewers testing the connector |
| `privacy.md` | Privacy statement (the owner should read it before it is published under his name) |
| `icons/stoodfast.svg`, `icons/stoodfast-dark.svg`, `icons/stoodfast-mono.svg` | Icons: light, dark and single-colour |
| `icons/stoodfast-400.png`, `icons/stoodfast-512-padded.png`, `icons/stoodfast-1024.png` | The same icon as PNG, drawn from the SVG by `scripts/build_icons.py`: 400 x 400, 512 x 512 with 10 percent clear space on every side, and 1024 x 1024 |
| `antigravity/plugin/` | The plugin folder for the Antigravity Marketplace: `plugin.json`, `mcp_config.json`, `README.md`, `assets/logo.png` |
| `../gemini-extension.json` | Manifest for the Gemini CLI extensions gallery (must be at the top of the repository) |
| `../plugin.json`, `../mcp.json` | Agent Plugins 1.0.0 manifests: Cursor's marketplace reads them from the repository; ChatGPT's ZIP is built from them |
| `well-known/mcp.json`, `well-known/mcp/server-card.json` | Server card to serve from the site at `/.well-known/` (generated: `npm run server-card` in `worker/`) |
| `mcp-registry/server.json` | Manifest for the official MCP Registry (validated against its 2025-12-11 schema) |
| `claude/listing.md` | Field-by-field text for the Claude connectors directory |
| `chatgpt/listing.md` | Field-by-field text for ChatGPT (connector / app listing, and a GPT Action from the OpenAPI file) |
| `gemini/listing.md` | Field-by-field text and settings for Gemini (Gemini CLI and the Agent Development Kit) |

## Plugin manifests and the formats they follow

All of them are written by `python scripts/build_plugin_files.py` from `descriptions.md` (the short description and
keywords), `example-prompts.md` (three starter prompts), `connector-url.txt` (the address) and `js/package.json` (the
version); `--check` fails when a file on disk differs, and a test runs it. Each was checked on 15 December 2026
against the format its directory documents:

| File | Format, as documented at | Checked how |
| --- | --- | --- |
| `gemini-extension.json` | https://github.com/google-gemini/gemini-cli/blob/main/docs/extensions/reference.md (fields `name`, `version`, `description`, `mcpServers`; `httpUrl` for a Streamable HTTP server is in `docs/tools/mcp-server.md`) and https://geminicli.com/docs/extensions/releasing/ (the file "in the absolute root of the repository", plus the GitHub topic `gemini-cli-extension`) | Read against the reference by hand; Gemini CLI is not installed on the build machine, so `gemini extensions install` was not run. The reference expects the name to match the extension's folder name: the manifest says `stoodfast`. |
| `plugin.json` | https://agent-plugins.org/schemas/1.0.0/plugin.schema.json | Valid against that schema (JSON Schema validator). |
| `mcp.json` | https://agent-plugins.org/schemas/1.0.0/mcp.schema.json | Valid against that schema. |
| `plugin.json` + `mcp.json` for Cursor | https://docs.grok.com/build/agents-window/reference/plugins (the page Cursor's documentation address forwards to; it names its product "Grok Build" and accepts "a valid root plugin.json for an Agent Plugin") | The two files are the Agent Plugins form that page accepts. The page's own `.cursor-plugin/plugin.json` form (the only one with a `logo` field) is not used, because the page does not say which manifest wins when a repository has both. |
| `antigravity/plugin/plugin.json`, `mcp_config.json` | https://antigravity.google/docs/build-plugins and https://antigravity.google/schemas/v1/plugin.json | Valid against that schema, and `agy plugin validate --strict` (Antigravity CLI 1.5.30) passes with no finding. It is a folder of its own because at the top of this repository Antigravity's validator warns that the Agent Plugins files beside it are ignored. |
| ChatGPT's ZIP (`--chatgpt-zip`) | https://developers.openai.com/plugins/build/plugins and https://developers.openai.com/plugins/deploy/submission | `plugin.json` in the ZIP is valid against the Agent Plugins schema, with the listing fields under `extensions.com.openai.interface` and their length limits tested. Its `mcp.json` carries `extensions.com.openai.auth.type: "none"` on the server entry, as OpenAI's page shows; that key is not in the Agent Plugins 1.0.0 schema, so it is added only inside the ZIP and the `mcp.json` in the repository stays strictly valid. The ZIP is built only when a support page, a terms page and the dashboard category are given. |

Submission forms change. Each `listing.md` gives the text for the fields these directories have asked for; check
the directory's current form before submitting, and keep the wording of `descriptions.md` as the one source.

The connector's address is recorded in `connector-url.txt` (`https://mcp.stoodfast.com`). It appears in
`mcp-registry/server.json`, the three `listing.md` files, `well-known/`, the plugin manifests and the OpenAPI document
of the hosted API. If the address ever changes, one command sets it in all of them:

```text
python scripts/set_connector_url.py https://<the new address>
```

(Before an address exists, the files carry the placeholder `https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev`,
in capitals so that it cannot be mistaken for a working address.)

The files that go onto stoodfast.com itself (OpenAPI file, server card, icon, privacy page) are in `../site-files/`,
ready to copy, with a note of where each goes.
