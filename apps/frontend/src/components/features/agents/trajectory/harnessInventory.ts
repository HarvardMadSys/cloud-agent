import { asRecord } from '@/lib/record';
import type { HarnessInventory, HarnessMcpServer } from './trajectorySteps';

function harnessTools(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((name): name is string => typeof name === 'string' && name.trim().length > 0);
}

function harnessMcpServers(value: unknown): HarnessMcpServer[] {
  if (!Array.isArray(value)) return [];
  const servers: HarnessMcpServer[] = [];
  for (const entry of value) {
    const server = asRecord(entry);
    const name = typeof server.name === 'string' ? server.name.trim() : '';
    if (!name) continue;
    servers.push({ name, status: typeof server.status === 'string' ? server.status : null });
  }
  return servers;
}

/**
 * Read the harness a lifecycle event reported, if it reported one. The platform replaces an
 * oversized value with a text preview, which is no record of what a session loaded, so only an
 * object is read. An inventory that names no tool, no server and no permission mode is nothing
 * either.
 */
export function harnessOf(payload: Record<string, unknown>): HarnessInventory | null {
  const reported = payload.harness;
  if (!reported || typeof reported !== 'object' || Array.isArray(reported)) return null;
  const harness = reported as Record<string, unknown>;
  const tools = harnessTools(harness.tools);
  const mcpServers = harnessMcpServers(harness.mcp_servers);
  const mode = harness.permission_mode;
  const permissionMode = typeof mode === 'string' && mode.trim() ? mode : null;
  if (tools.length === 0 && mcpServers.length === 0 && permissionMode === null) return null;
  return {
    runtimeVersion: typeof payload.runtime_version === 'string' ? payload.runtime_version : null,
    model: typeof payload.model === 'string' ? payload.model : null,
    permissionMode,
    tools,
    toolsTruncated: harness.tools_truncated === true,
    mcpServers,
  };
}
