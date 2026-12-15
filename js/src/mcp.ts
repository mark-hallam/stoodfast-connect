/**
 * MCP over JSON-RPC 2.0, independent of transport: one message in, one response out.
 * The hosted Worker (worker/src/index.ts) wraps this in stateless Streamable HTTP.
 * The same behaviour as python/src/stoodfast/mcp_server.py; both read the shared spec.
 *
 * Two protocol eras are served:
 *   handshake era: initialize / notifications/initialized (versions in PROTOCOL_VERSIONS);
 *   modern era (2026-07-28): no handshake; server/discover, and every request carries its
 *   protocol version in params._meta. Results then carry resultType, and cacheable results
 *   carry cacheScope and ttlMs. All data here is public and read-only, so cacheScope is public.
 */
import type { Library } from "./actions.ts";
import { SPEC } from "./spec.ts";
import type { Dict } from "./types.ts";

export const SERVER_VERSION = "0.1.1";
export const PROTOCOL_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"];
export const MODERN_VERSIONS = ["2026-07-28"];
export const META_VERSION = "io.modelcontextprotocol/protocolVersion";
export const META_SERVER_INFO = "io.modelcontextprotocol/serverInfo";
export const UNSUPPORTED_PROTOCOL_VERSION = -32022;
export const HEADER_MISMATCH = -32020;
const LIST_TTL_MS = 3_600_000;
const READ_TTL_MS = 600_000;
const CACHEABLE: Record<string, number> = {
  "server/discover": LIST_TTL_MS, "tools/list": LIST_TTL_MS, "resources/list": LIST_TTL_MS,
  "resources/templates/list": LIST_TTL_MS, "resources/read": READ_TTL_MS,
};

export interface JsonRpcResponse {
  jsonrpc: "2.0";
  id: string | number | null;
  result?: Dict;
  error?: { code: number; message: string; data?: unknown };
}

export function serverInfo(): Dict {
  return { name: SPEC.server.name, title: SPEC.server.title, version: SERVER_VERSION, websiteUrl: SPEC.server.website };
}

export function capabilities(): Dict {
  return { tools: { listChanged: false }, resources: { listChanged: false, subscribe: false } };
}

export function toolDefinitions(): Dict[] {
  return (SPEC.actions as Dict[]).map((a) => ({
    name: a.name, title: a.title, description: a.description, inputSchema: a.inputSchema,
    annotations: { title: a.title, readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: true },
  }));
}

export function resourceDefinitions(): Dict[] {
  return (SPEC.resources as Dict[]).map((r) => ({ uri: r.uri, name: r.name, title: r.title, description: r.description, mimeType: r.mimeType }));
}

class RpcError extends Error {
  code: number;
  constructor(code: number, message: string) { super(message); this.code = code; }
}

export const rpcError = (id: JsonRpcResponse["id"], code: number, message: string, data?: unknown): JsonRpcResponse =>
  ({ jsonrpc: "2.0", id, error: data === undefined ? { code, message } : { code, message, data } });

/** True when the message is a request of the modern era (it names its own protocol version). */
export function isModern(message: unknown): boolean {
  const m = message as Dict;
  return !!m && typeof m === "object" && (m.method === "server/discover" || (m.params?._meta && typeof m.params._meta === "object" && META_VERSION in m.params._meta));
}

async function dispatch(lib: Library, method: string, params: Dict): Promise<Dict> {
  if (method === "initialize") {
    const asked = params.protocolVersion;
    return {
      protocolVersion: PROTOCOL_VERSIONS.includes(asked) ? asked : PROTOCOL_VERSIONS[0],
      capabilities: capabilities(), serverInfo: serverInfo(), instructions: SPEC.server.instructions,
    };
  }
  if (method === "server/discover") {
    return { supportedVersions: [...MODERN_VERSIONS], capabilities: capabilities(), instructions: SPEC.server.instructions,
      _meta: { [META_SERVER_INFO]: serverInfo() } };
  }
  if (method === "ping") return {};
  if (method === "tools/list") return { tools: toolDefinitions() };
  if (method === "tools/call") {
    const name = params.name;
    const args = params.arguments ?? {};
    if (typeof name !== "string" || !(SPEC.actions as Dict[]).some((a) => a.name === name)) throw new RpcError(-32602, `unknown tool: ${String(name).slice(0, 80)}`);
    if (args === null || typeof args !== "object" || Array.isArray(args)) throw new RpcError(-32602, "arguments must be an object");
    const envelope = await lib.run(name, args);
    return { content: [{ type: "text", text: JSON.stringify(envelope) }], structuredContent: envelope, isError: !envelope.ok };
  }
  if (method === "resources/list") return { resources: resourceDefinitions() };
  if (method === "resources/templates/list") return { resourceTemplates: [] };
  if (method === "resources/read") {
    const r = (SPEC.resources as Dict[]).find((x) => x.uri === params.uri);
    if (!r) throw new RpcError(-32002, `resource not found: ${String(params.uri).slice(0, 120)}`);
    try {
      const doc = await lib.store.read(r.path);
      return { contents: [{ uri: r.uri, mimeType: r.mimeType, text: doc.text }] };
    } catch (e) {
      throw new RpcError(-32002, `resource unavailable: ${(e as Error)?.message ?? "error"}`);
    }
  }
  throw new RpcError(-32601, `method not found: ${method.slice(0, 80)}`);
}

/** One JSON-RPC message in, one response out (null for a notification or a response). */
export async function handleMessage(lib: Library, message: unknown): Promise<JsonRpcResponse | null> {
  const m = message as Dict;
  if (!m || typeof m !== "object" || Array.isArray(m) || m.jsonrpc !== "2.0") return rpcError(null, -32600, "not a JSON-RPC 2.0 message");
  const id = m.id as JsonRpcResponse["id"];
  if (typeof m.method !== "string") {
    return !("id" in m) || "result" in m || "error" in m ? null : rpcError(id ?? null, -32600, "missing method");
  }
  if (!("id" in m)) return null;                                   // notifications need no answer
  const params = m.params ?? {};
  if (params === null || typeof params !== "object" || Array.isArray(params)) return rpcError(id, -32602, "params must be an object");
  const meta: Dict = params._meta && typeof params._meta === "object" ? params._meta : {};
  const modern = m.method === "server/discover" || META_VERSION in meta;
  if (modern && META_VERSION in meta && !MODERN_VERSIONS.includes(meta[META_VERSION])) {
    return rpcError(id, UNSUPPORTED_PROTOCOL_VERSION, "Unsupported protocol version", { supported: [...MODERN_VERSIONS], requested: meta[META_VERSION] });
  }
  let result: Dict;
  try {
    result = await dispatch(lib, m.method, params);
  } catch (e) {
    if (e instanceof RpcError) return rpcError(id, e.code, e.message);
    return rpcError(id, -32603, `internal error (${(e as Error)?.name ?? "error"})`);
  }
  if (modern) {
    result.resultType = "complete";
    if (m.method in CACHEABLE) {
      result.cacheScope = "public";
      result.ttlMs = CACHEABLE[m.method];
    }
  }
  return { jsonrpc: "2.0", id, result };
}
