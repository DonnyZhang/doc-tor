import { apiRequest } from "@/api/client";

export interface McpJsonRpcError {
  code: number;
  message: string;
}

export interface McpJsonRpcResponse<T = Record<string, unknown>> {
  jsonrpc: "2.0";
  id: number | string | null;
  result?: T;
  error?: McpJsonRpcError;
}

export interface McpInitializeResult {
  protocolVersion: string;
  serverInfo: {
    name: string;
    version: string;
  };
  capabilities: Record<string, unknown>;
}

export interface McpToolDefinition {
  name: string;
  description: string;
  inputSchema?: {
    properties?: Record<string, unknown>;
    required?: string[];
  };
}

export interface McpResourceDefinition {
  uri: string;
  name: string;
  description: string;
  mimeType: string;
}

export interface McpToolCallResult {
  content: Array<{ type: string; text: string }>;
  structuredContent?: Record<string, unknown>;
  isError?: boolean;
}

export interface McpInspectSummary {
  protocolVersion: string;
  serverName: string;
  serverVersion: string;
  tools: McpToolDefinition[];
  resources: McpResourceDefinition[];
}

let rpcSeq = 1;

async function rpc<T>(method: string, params: Record<string, unknown> = {}): Promise<T> {
  const res = await apiRequest<McpJsonRpcResponse<T>>("/mcp", {
    method: "POST",
    body: {
      jsonrpc: "2.0",
      id: rpcSeq++,
      method,
      params,
    },
  });
  if (res.error) {
    throw new Error(`${res.error.code}: ${res.error.message}`);
  }
  if (res.result === undefined) {
    throw new Error(`Empty MCP result for ${method}`);
  }
  return res.result;
}

export const mcpApi = {
  rpc,

  async inspect(): Promise<McpInspectSummary> {
    const [init, toolsRes, resourcesRes] = await Promise.all([
      rpc<McpInitializeResult>("initialize", {
        protocolVersion: "2025-03-26",
        clientInfo: { name: "doc-tor-web", version: "0.4.1" },
      }),
      rpc<{ tools: McpToolDefinition[] }>("tools/list"),
      rpc<{ resources: McpResourceDefinition[] }>("resources/list"),
    ]);
    return {
      protocolVersion: init.protocolVersion,
      serverName: init.serverInfo?.name || "doc-tor-ontology-mcp",
      serverVersion: init.serverInfo?.version || "",
      tools: toolsRes.tools || [],
      resources: resourcesRes.resources || [],
    };
  },

  callTool(name: string, args: Record<string, unknown> = {}): Promise<McpToolCallResult> {
    return rpc<McpToolCallResult>("tools/call", {
      name,
      arguments: args,
    });
  },
};
