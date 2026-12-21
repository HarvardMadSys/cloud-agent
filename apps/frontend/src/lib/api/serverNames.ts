import { getComputeServers } from './compute';

/** A sandbox host's server: the name Admin → Servers shows and the server to open. */
export interface ServerName {
  name: string;
  allocationId: string;
}

/**
 * Each sandbox host the server inventory knows, by host id (`compute-…`).
 * A host no server claims, such as one removed from the inventory, is absent.
 */
export async function getServerNames(signal?: AbortSignal): Promise<Map<string, ServerName>> {
  const snapshot = await getComputeServers(signal);
  const names = new Map(snapshot.allocations.map((item) => [item.id, item.name]));
  const byHost = new Map<string, ServerName>();
  for (const host of snapshot.hosts) {
    const name = host.allocation_id ? names.get(host.allocation_id) : undefined;
    if (host.allocation_id && name)
      byHost.set(host.host, { name, allocationId: host.allocation_id });
  }
  return byHost;
}
