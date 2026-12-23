import { listMcpConnections } from '@/lib/api/mcp';
import { keptRead } from '@/lib/query/keptRead';

const MCP_CONNECTIONS = 'mcp-connections';

/** The account's MCP servers, which Settings shows and a new task offers. */
export const mcpServers = keptRead(MCP_CONNECTIONS, () => listMcpConnections());

export function mcpConnectionsKey(account: string | undefined) {
  return [MCP_CONNECTIONS, account ?? null];
}
