import type { McpConnectionsApi } from '@/lib/api/mcp';
import { appQueryClient } from '@/lib/query/appQueryClient';

/** The account's MCP servers in `appQueryClient`, which a new task offers. */
export function mcpConnectionsKey(account: string | undefined) {
  return ['mcp-connections', account ?? null];
}

/** Hands New task what Settings has just read, ahead of any read sent before it. */
export function keepMcpConnections(account: string | undefined, answer: McpConnectionsApi) {
  const queryKey = mcpConnectionsKey(account);
  appQueryClient.setQueryData(queryKey, answer);
  void appQueryClient.cancelQueries({ queryKey });
}
