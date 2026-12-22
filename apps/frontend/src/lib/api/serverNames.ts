import { getComputeServers } from './compute';

export interface ServerName {
  name: string;
  allocationId: string;
}

/** By host id (`compute-…`); a host that no server claims is absent. */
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
