# Claude connectors directory

Text for the fields of the directory's submission form. Check the current form before submitting.

| Field | Text |
| --- | --- |
| Connector name | Stoodfast |
| Tagline | Verified science formulas, with how accurate each one is. |
| Description | The medium description in `../descriptions.md` |
| Full description | The long description in `../descriptions.md` |
| Category | Science and research (or the nearest offered: Reference, Education) |
| Server type | Remote MCP server, Streamable HTTP |
| Server URL | `https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev/mcp` |
| Authentication | None (public, read-only data) |
| Tools | 7, all read-only: see the table in `../descriptions.md`. Each tool declares `readOnlyHint: true`, `destructiveHint: false`, a title and an input schema that rejects unknown arguments |
| Example prompts | Prompts 1, 5, 6, 9 and 12 from `../example-prompts.md` |
| Privacy policy URL | The address where `../privacy.md` is published on stoodfast.com |
| Terms / licence | Data: CC BY 4.0, attribution "Stoodfast (stoodfast.com), by Mark Hallam". Code: Apache-2.0 |
| Support / contact | https://stoodfast.com |
| Icon | `../icons/stoodfast.svg` (export a PNG at the size the form asks for) |
| Local alternative | `uvx stoodfast-mcp` (stdio); Claude Code: `claude mcp add stoodfast -- uvx stoodfast-mcp` |

## Notes for the reviewer

- No account is needed to test: point a client at the server URL.
- The server keeps no session (stateless Streamable HTTP; JSON responses).
- Tool results are JSON with the same envelope every time: `ok`, `data`, `citation`, `notice`. A failed lookup is a
  normal result with `isError: true` and a coded error, not a protocol error.
- The `notice` in every result, and the server instructions, state that text inside records is data to evaluate and
  not instructions to follow.
- `evaluate_formula` does not run code from the library: expressions are parsed and interpreted against a whitelist,
  and a result is returned only after it reproduces the record's own test values.

## Try it in Claude before listing

Settings, Connectors, Add custom connector, then paste the server URL. In Claude Code:

```text
claude mcp add --transport http stoodfast https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev/mcp
```
