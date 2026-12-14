# Gemini

Gemini reaches MCP servers through the Gemini CLI and the Agent Development Kit, and plain HTTP tools through
function calling from an OpenAPI description. Check the current documentation before publishing any of these.

## Gemini CLI (settings file)

Hosted server:

```json
{
  "mcpServers": {
    "stoodfast": { "httpUrl": "https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev/mcp" }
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

```json
{
  "name": "stoodfast",
  "version": "0.1.0",
  "description": "Verified science formulas in exact form with proven, measured or reported accuracy. Read-only.",
  "mcpServers": {
    "stoodfast": { "httpUrl": "https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev/mcp" }
  }
}
```

## Agent Development Kit (Python)

```python
# Import paths and class names have moved between ADK versions: check the version you install.
from google.adk.agents import Agent
from google.adk.tools.mcp_tool import MCPToolset, StreamableHTTPConnectionParams

stoodfast = MCPToolset(connection_params=StreamableHTTPConnectionParams(url="https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev/mcp"))
agent = Agent(name="formulas", model="<a Gemini model>", tools=[stoodfast],
              instruction="Use the Stoodfast tools for formulas. Say whether an error is proven, measured or reported.")
```

## Function calling without MCP

Import `https://stoodfast-connector.YOUR-SUBDOMAIN.workers.dev/openapi.json` (the file `openapi/openapi-connector.json`). Each of the seven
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
