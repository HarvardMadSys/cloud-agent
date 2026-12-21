// The harness a runtime reported starting, read from its lifecycle record.

import { asRecord } from './payload';
import type { HarnessInventory, HarnessMcpServer } from './trajectorySteps';

/** The tool names a report listed, in the order it listed them. */
function harnessTools(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((name): name is string => typeof name === 'string' && name.trim().length > 0);
}

/** The MCP servers a report named, each with the status it gave that server. */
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
 * Read the harness a lifecycle event reported, if it reported one.
 *
 * An inventory is an object or it is nothing. The platform bounds an event
 * payload by replacing an oversized value with a text preview, and a preview is
 * not a record of what a session loaded, so it is refused here rather than
 * parsed for whatever names it happens to contain. An inventory that names no
 * tool, no server and no permission mode is nothing either: the tabs it would
 * open have nothing to show.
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
