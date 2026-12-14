# @stoodfast/mcp

The [Stoodfast](https://stoodfast.com) formula library as an MCP (Model Context Protocol) server over stdio, for
Node. Read-only; no account.

```text
npx -y @stoodfast/mcp
```

Claude Code:

```text
claude mcp add stoodfast -- npx -y @stoodfast/mcp
```

Claude Desktop, Cursor, VS Code and other MCP clients:

```json
{ "mcpServers": { "stoodfast": { "command": "npx", "args": ["-y", "@stoodfast/mcp"] } } }
```

Tools: `search_formulas`, `get_formula`, `evaluate_formula`, `get_accuracy`, `get_claims`, `cite_formula`,
`related_formulas`. Every result carries a citation block: source URL, fingerprint, SHA-256 of the bytes read,
retrieval date, licence and attribution.

It reads https://stoodfast.com over `fetch` (small files, cached in memory) and evaluates in float64 through a
strict whitelist interpreter: nothing from a record is executed, and a value is returned only when the evaluator
reproduces the record's own test values. Formulas that need arbitrary precision are answered with `needs_mpmath`.

Which server to use:

| | `npx -y @stoodfast/mcp` (this one) | `uvx stoodfast-mcp` (Python) |
| --- | --- | --- |
| Needs | Node 20+ and a network connection | Python 3.9+ (uv) |
| Works offline | no | yes: carries a snapshot of the library |
| Evaluation | float64, about 15 digits | any precision (mpmath) |

This package is the stdin/stdout transport only; the actions are in
[`@stoodfast/formulas`](https://www.npmjs.com/package/@stoodfast/formulas).

Code: Apache-2.0. Data: CC BY 4.0, attribution "Stoodfast (stoodfast.com), by Mark Hallam".

<!-- Ownership marker read by the MCP Registry: -->
mcp-name: com.stoodfast/formulas
