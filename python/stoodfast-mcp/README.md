# stoodfast-mcp

The MCP (Model Context Protocol) server of the [Stoodfast](https://stoodfast.com) formula library, over stdio.
Read-only. Works offline from a bundled snapshot.

```text
uvx stoodfast-mcp
```

Claude Code:

```text
claude mcp add stoodfast -- uvx stoodfast-mcp
```

Claude Desktop, Cursor, VS Code and other MCP clients:

```json
{ "mcpServers": { "stoodfast": { "command": "uvx", "args": ["stoodfast-mcp"] } } }
```

Tools: `search_formulas`, `get_formula`, `evaluate_formula`, `get_accuracy`, `get_claims`, `cite_formula`,
`related_formulas`. Every result carries a citation block: source URL, fingerprint, retrieval date, licence and
attribution.

This package is a thin entry point; the server and the library are in the
[`stoodfast`](https://pypi.org/project/stoodfast/) package.

Code: Apache-2.0. Data: CC BY 4.0, attribution "Stoodfast (stoodfast.com), by Mark Hallam".

<!-- Ownership marker read by the MCP Registry: -->
mcp-name: com.stoodfast/formulas
