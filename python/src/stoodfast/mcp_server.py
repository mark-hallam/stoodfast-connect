"""MCP server over stdio: the Stoodfast action layer as tools, for any MCP client.

    uvx stoodfast-mcp                       (or: stoodfast mcp, python -m stoodfast.mcp_server)
    Claude Code:    claude mcp add stoodfast -- uvx stoodfast-mcp
    Claude Desktop, Cursor and others: {"mcpServers": {"stoodfast": {"command": "uvx", "args": ["stoodfast-mcp"]}}}

Read-only. Standard library only: newline-delimited JSON-RPC 2.0 as the MCP stdio
transport defines it. Tools, descriptions and input schemas come from the shared
spec (data/actions.json), the same file the hosted HTTP server uses.
"""
from __future__ import annotations

import json
import sys
from typing import Optional

from . import __connector_version__, __version__, spec
from .actions import Library
from .store import snapshot_release

# Two protocol eras are served, as MCP clients expect in 2026:
#   handshake era: initialize / notifications/initialized, versions below;
#   modern era (2026-07-28): no handshake; server/discover, and every request carries its
#   protocol version in params._meta. Results then carry resultType, and cacheable results
#   carry cacheScope and ttlMs. All data here is public and read-only, so cacheScope is public.
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MODERN_VERSIONS = ("2026-07-28",)
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_SERVER_INFO = "io.modelcontextprotocol/serverInfo"
UNSUPPORTED_PROTOCOL_VERSION = -32022
LIST_TTL_MS = 3_600_000
READ_TTL_MS = 600_000
CACHEABLE = {"server/discover": LIST_TTL_MS, "tools/list": LIST_TTL_MS, "resources/list": LIST_TTL_MS,
             "resources/templates/list": LIST_TTL_MS, "resources/read": READ_TTL_MS}
MAX_LINE_BYTES = 1_000_000
STATUS_URI = "stoodfast://status"


def tool_definitions() -> list:
    out = []
    for a in spec.load()["actions"]:
        out.append({
            "name": a["name"], "title": a["title"], "description": a["description"],
            "inputSchema": a["inputSchema"],
            "annotations": {"title": a["title"], "readOnlyHint": True, "destructiveHint": False,
                            "idempotentHint": True, "openWorldHint": True},
        })
    return out


def resource_definitions() -> list:
    out = [{"uri": r["uri"], "name": r["name"], "title": r["title"], "description": r["description"],
            "mimeType": r["mimeType"]} for r in spec.load()["resources"]]
    out.append({"uri": STATUS_URI, "name": "status", "title": "Connector state",
                "description": "Where this server's data comes from: mode, snapshot and cache dates, counts, licence.",
                "mimeType": "application/json"})
    return out



def connector_version() -> str:
    """The version of the stoodfast-mcp package when it is installed, else the connector code version of this package."""
    try:
        from importlib import metadata
        return metadata.version("stoodfast-mcp")
    except Exception:                                 # not installed (the server was started as `stoodfast mcp`)
        return __connector_version__


class Server:
    def __init__(self, library: Optional[Library] = None):
        self.library = library or Library()

    # -- JSON-RPC -----------------------------------------------------------
    @staticmethod
    def _error(msg_id, code: int, message: str, data=None) -> dict:
        err = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": msg_id, "error": err}

    @staticmethod
    def server_info() -> dict:
        server = spec.load()["server"]
        # version: the connector's own (the stoodfast-mcp package when it is what was installed). The library package
        # and the date of its copy of the library are named beside it, each as what it is.
        release = snapshot_release()
        return {"name": server["name"], "title": server["title"], "version": connector_version(),
                "websiteUrl": server["website"],
                "description": f"Library package stoodfast {__version__}"
                               + (f"; its copy of the library is the site release {release}." if release else ".")}

    @staticmethod
    def capabilities() -> dict:
        return {"tools": {"listChanged": False}, "resources": {"listChanged": False, "subscribe": False}}

    def handle(self, message) -> Optional[dict]:
        """One JSON-RPC message in, one response out (None for a notification)."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return self._error(None, -32600, "not a JSON-RPC 2.0 message")
        method, msg_id, params = message.get("method"), message.get("id"), message.get("params") or {}
        if not isinstance(method, str):
            return None if "id" not in message or "result" in message or "error" in message \
                else self._error(msg_id, -32600, "missing method")
        if "id" not in message:
            return None                                          # notifications need no answer
        if not isinstance(params, dict):
            return self._error(msg_id, -32602, "params must be an object")
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        modern = method == "server/discover" or META_VERSION in meta
        if modern and META_VERSION in meta and meta[META_VERSION] not in MODERN_VERSIONS:
            return self._error(msg_id, UNSUPPORTED_PROTOCOL_VERSION, "Unsupported protocol version",
                               {"supported": list(MODERN_VERSIONS), "requested": meta[META_VERSION]})
        try:
            result = self._dispatch(method, params)
        except _RpcError as e:
            return self._error(msg_id, e.code, e.message)
        except Exception as e:                                   # never let a bug kill the session
            return self._error(msg_id, -32603, f"internal error ({type(e).__name__})")
        if modern:
            result["resultType"] = "complete"
            if method in CACHEABLE:
                result["cacheScope"] = "public"
                result["ttlMs"] = CACHEABLE[method]
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def _dispatch(self, method: str, params: dict) -> dict:
        if method == "initialize":
            asked = params.get("protocolVersion")
            version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
            return {"protocolVersion": version, "capabilities": self.capabilities(),
                    "serverInfo": self.server_info(), "instructions": spec.load()["server"]["instructions"]}
        if method == "server/discover":
            return {"supportedVersions": list(MODERN_VERSIONS), "capabilities": self.capabilities(),
                    "instructions": spec.load()["server"]["instructions"],
                    "_meta": {META_SERVER_INFO: self.server_info()}}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": tool_definitions()}
        if method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            if not isinstance(name, str) or name not in {a["name"] for a in spec.load()["actions"]}:
                raise _RpcError(-32602, f"unknown tool: {str(name)[:80]}")
            if not isinstance(args, dict):
                raise _RpcError(-32602, "arguments must be an object")
            envelope = self.library.run(name, args)
            return {"content": [{"type": "text", "text": json.dumps(envelope, ensure_ascii=False, separators=(",", ":"),
                                                                    allow_nan=False)}],
                    "structuredContent": envelope, "isError": not envelope["ok"]}
        if method == "resources/list":
            return {"resources": resource_definitions()}
        if method == "resources/templates/list":
            return {"resourceTemplates": []}
        if method == "resources/read":
            uri = params.get("uri")
            if uri == STATUS_URI:
                return {"contents": [{"uri": uri, "mimeType": "application/json",
                                      "text": json.dumps(self.library.info(), indent=1)}]}
            for r in spec.load()["resources"]:
                if r["uri"] == uri:
                    try:
                        doc = self.library.store.read(r["path"])
                    except Exception as e:
                        raise _RpcError(-32002, f"resource unavailable: {getattr(e, 'message', type(e).__name__)}")
                    return {"contents": [{"uri": uri, "mimeType": r["mimeType"], "text": doc.text()}]}
            raise _RpcError(-32002, f"resource not found: {str(uri)[:120]}")
        raise _RpcError(-32601, f"method not found: {method[:80]}")

    # -- stdio --------------------------------------------------------------
    def serve(self, stdin=None, stdout=None) -> int:
        stdin = stdin or sys.stdin.buffer
        stdout = stdout or sys.stdout.buffer

        def send(obj):
            stdout.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n")
            stdout.flush()
        while True:
            line = stdin.readline(MAX_LINE_BYTES + 1)
            if not line:
                return 0
            if len(line) > MAX_LINE_BYTES:
                while line and not line.endswith(b"\n"):          # discard the rest of the oversized line
                    line = stdin.readline(MAX_LINE_BYTES)
                send(self._error(None, -32600, f"message larger than {MAX_LINE_BYTES} bytes"))
                continue
            if not line.strip():
                continue
            try:
                message = json.loads(line.decode("utf-8"))
            except (ValueError, UnicodeDecodeError, RecursionError):
                send(self._error(None, -32700, "parse error"))
                continue
            if isinstance(message, list):                         # JSON-RPC batch (older protocol versions)
                replies = [r for r in (self.handle(m) for m in message[:50]) if r is not None]
                if replies:
                    send(replies)
                continue
            reply = self.handle(message)
            if reply is not None:
                send(reply)


class _RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code, self.message = code, message


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        return 0
    if len(sys.argv) > 1 and sys.argv[1] == "--version":
        release = snapshot_release()
        print(f"stoodfast-mcp {connector_version()} (library package stoodfast {__version__}"
              + (f"; library copy: site release {release})" if release else ")"))
        return 0
    try:
        return Server().serve()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
