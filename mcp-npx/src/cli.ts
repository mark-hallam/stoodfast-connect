#!/usr/bin/env node
/**
 * stoodfast-mcp for Node: the Stoodfast formula library as an MCP server over stdio.
 *
 *     npx -y @stoodfast/mcp
 *     Claude Code:  claude mcp add stoodfast -- npx -y @stoodfast/mcp
 *     Others:       {"mcpServers": {"stoodfast": {"command": "npx", "args": ["-y", "@stoodfast/mcp"]}}}
 *
 * Read-only. It answers from https://stoodfast.com over fetch (small files, cached in memory),
 * so it needs a network connection; `uvx stoodfast-mcp` (Python) is the one that works offline
 * and evaluates at any precision. This file is only the stdin/stdout transport: newline-delimited
 * JSON-RPC 2.0, as the MCP stdio transport defines it. Everything else is @stoodfast/formulas.
 *
 * Environment: STOODFAST_BASE_URL (default https://stoodfast.com; plain http for localhost only).
 */
import { createInterface } from "node:readline";
import { Library } from "@stoodfast/formulas";
import { handleMessage, rpcError, SERVER_VERSION } from "@stoodfast/formulas/mcp";

const MAX_LINE_CHARS = 1_000_000;
const MAX_BATCH = 50;

export async function serve(input: NodeJS.ReadableStream, output: NodeJS.WritableStream, library?: Library): Promise<void> {
  const lib = library ?? new Library({ baseUrl: process.env.STOODFAST_BASE_URL || undefined });
  const send = (message: unknown) => { output.write(JSON.stringify(message) + "\n"); };
  // One message at a time, in order: answers come back in the order the requests arrived.
  let queue: Promise<void> = Promise.resolve();
  const lines = createInterface({ input, crlfDelay: Infinity });
  lines.on("line", (line) => {
    queue = queue.then(async () => {
      if (!line.trim()) return;
      if (line.length > MAX_LINE_CHARS) { send(rpcError(null, -32600, `message larger than ${MAX_LINE_CHARS} characters`)); return; }
      let message: unknown;
      try { message = JSON.parse(line); } catch { send(rpcError(null, -32700, "parse error")); return; }
      if (Array.isArray(message)) {                              // JSON-RPC batch (older protocol versions)
        const replies = [];
        for (const one of message.slice(0, MAX_BATCH)) {
          const reply = await handleMessage(lib, one);
          if (reply) replies.push(reply);
        }
        if (replies.length) send(replies);
        return;
      }
      const reply = await handleMessage(lib, message);
      if (reply) send(reply);
    }).catch(() => { send(rpcError(null, -32603, "internal error")); });
  });
  await new Promise<void>((resolve) => lines.once("close", resolve));
  await queue;
}

const argument = process.argv[2];
if (argument === "--version") {
  console.log(`@stoodfast/mcp ${SERVER_VERSION}`);
} else if (argument === "--help" || argument === "-h") {
  console.log("stoodfast-mcp: the Stoodfast formula library as an MCP server over stdio (read-only).\n" +
    "Usage: npx -y @stoodfast/mcp        Add it to an MCP client as a stdio server with that command.\n" +
    "Environment: STOODFAST_BASE_URL (default https://stoodfast.com).");
} else {
  await serve(process.stdin, process.stdout);
}
