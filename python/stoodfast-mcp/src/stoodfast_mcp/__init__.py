"""stoodfast-mcp: the stdio MCP server of the Stoodfast formula library.

This package exists so that `uvx stoodfast-mcp` works in one step. The server
itself lives in the `stoodfast` package (stoodfast.mcp_server); this one depends
on it, with mpmath, and exposes the same entry point.
"""
from stoodfast.mcp_server import main

__all__ = ["main"]
