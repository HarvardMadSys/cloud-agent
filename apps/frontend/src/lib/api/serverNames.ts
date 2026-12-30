import type { ComputeServerSnapshot } from './compute';

export interface ServerName {
  name: string;
  allocationId: string;
}

/** By host id (`compute-…`); a host that no server claims is absent. */
export function serverNames(snapshot: ComputeServerSnapshot): Map<string, ServerName> {
  const names = new Map(snapshot.allocations.map((item) => [item.id, item.name]));
  const byHost = new Map<string, ServerName>();
  for (const host of snapshot.hosts) {
    const name = host.allocation_id ? names.get(host.allocation_id) : undefined;
    if (host.allocation_id && name)
      byHost.set(host.host, { name, allocationId: host.allocation_id });
  }
  return byHost;
}

/**
 * What the Servers page calls the server of each host: the name it was given or, where no server
 * claims the host, the one that the host reported.
 */
export function hostNames(snapshot: ComputeServerSnapshot): Map<string, string> {
  const names = serverNames(snapshot);
  return new Map(
    snapshot.hosts.map(({ host, physical_host }) => [
      host,
      names.get(host)?.name ?? (physical_host?.trim() || host),
    ]),
  );
}

/** Every server that a snapshot has, by the id of its host and of its lease. */
export function serversIn(snapshot: ComputeServerSnapshot): Map<string, string> {
  const names = serverNames(snapshot);
  const leased = snapshot.allocations.map(({ id, name }) => [id, name] as const);
  const hosts = snapshot.hosts.map(({ host }) => [host, names.get(host)?.name ?? host] as const);
  return new Map([...leased, ...hosts]);
}
