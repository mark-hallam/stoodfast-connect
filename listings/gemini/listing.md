# Gemini

Gemini reaches MCP servers through the Gemini CLI and the Agent Development Kit, and plain HTTP tools through
function calling from an OpenAPI description. Check the current documentation before publishing any of these.

## Gemini CLI (settings file)

Hosted server:

```json
{
  "mcpServers": {
    "stoodfast": { "httpUrl": "https://mcp.stoodfast.com/mcp" }
  }
}
```

Local server:

```json
{
  "mcpServers": {
    "stoodfast": { "command": "uvx", "args": ["stoodfast-mcp"] }
  }
}
```

## Gemini CLI extension manifest (`gemini-extension.json`)

The manifest is the file `gemini-extension.json` at the top of this repository (written by
`scripts/build_plugin_files.py`, so its version and address stay in step with the packages). The Gemini CLI
extensions gallery lists a public repository that has that file at its top and carries the GitHub topic
`gemini-cli-extension`; users then install it with:

```text
gemini extensions install https://github.com/mark-hallam/stoodfast-connect
```

## Agent Development Kit (Python)

```python
# Import paths and class names have moved between ADK versions: check the version you install.
from google.adk.agents import Agent
from google.adk.tools.mcp_tool import MCPToolset, StreamableHTTPConnectionParams

stoodfast = MCPToolset(connection_params=StreamableHTTPConnectionParams(url="https://mcp.stoodfast.com/mcp"))
agent = Agent(name="formulas", model="<a Gemini model>", tools=[stoodfast],
              instruction="Use the Stoodfast tools for formulas. Say whether an error is proven, measured or reported.")
```

## Function calling without MCP

Import `https://mcp.stoodfast.com/openapi.json` (the file `openapi/openapi-connector.json`). Each of the seven
actions is one `GET /v1/<action>` operation with the same parameters as the MCP tool.

## Listing text

| Field | Text |
| --- | --- |
| Name | Stoodfast |
| Description | The short description in `../descriptions.md` |
| Long description | The long description in `../descriptions.md` |
| Category | Science, Research, Reference |
| Authentication | None |
| Privacy policy | The address where `../privacy.md` is published |
| Icon | `../icons/stoodfast.svg` |
| Example prompts | Prompts 1, 5, 6, 9 and 12 from `../example-prompts.md` |
