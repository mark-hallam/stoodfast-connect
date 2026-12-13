# Connector listing materials

Everything a directory or registry asks for when the Stoodfast connector is listed. These are the files to submit;
submitting them is the owner's step (see `../PUBLISHING.md`).

| File | Use |
| --- | --- |
| `descriptions.md` | Name, tagline, short and long descriptions, categories, keywords, tool list |
| `example-prompts.md` | Example prompts for listings and for reviewers testing the connector |
| `privacy.md` | Privacy statement (the owner should read it before it is published under his name) |
| `icons/stoodfast.svg`, `icons/stoodfast-dark.svg`, `icons/stoodfast-mono.svg` | Icons: light, dark and single-colour |
| `well-known/mcp.json`, `well-known/mcp/server-card.json` | Server card to serve from the site at `/.well-known/` (generated: `npm run server-card` in `worker/`) |
| `mcp-registry/server.json` | Manifest for the official MCP Registry (validated against its 2025-12-11 schema) |
| `claude/listing.md` | Field-by-field text for the Claude connectors directory |
| `chatgpt/listing.md` | Field-by-field text for ChatGPT (connector / app listing, and a GPT Action from the OpenAPI file) |
| `gemini/listing.md` | Field-by-field text and settings for Gemini (Gemini CLI and the Agent Development Kit) |

Submission forms change. Each `listing.md` gives the text for the fields these directories have asked for; check
the directory's current form before submitting, and keep the wording of `descriptions.md` as the one source.

The connector's address appears as `https://mcp.stoodfast.com/mcp` throughout. If it is deployed somewhere else,
replace it in `mcp-registry/server.json`, regenerate the server card (`npm run server-card -- <origin>` in `worker/`)
and rebuild the OpenAPI file's `servers` entry.
