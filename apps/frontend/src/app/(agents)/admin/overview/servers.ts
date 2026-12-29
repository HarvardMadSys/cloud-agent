// The servers as the Overview's lines, figures and leases take them, from the two answers that
// every other page names servers by.

import type { ComputeAllocation, ComputeServerSnapshot } from '@/lib/api/compute';
import { serverNames, type ServerName } from '@/lib/api/serverNames';

import { concurrencyFacts } from '../hosts/capacity';
import { isReporting, serverInventory } from '../hosts/format';
import { allocationHosts, currentServers, type ServerSummary } from '../hosts/serverStatus';
import type { RunnerPoolRead } from '../reads/servers';
import { SERVERS_HREF } from '../serverName';
import { serverHref } from '../serverNames';

export interface OverviewServer extends ServerSummary {
  /** Null for a server added by hand. */
  allocation: ComputeAllocation | null;
  /** When any of its agents last reported in. */
  lastSeen: string | null;
  href: string;
}

export interface OverviewServers {
  list: OverviewServer[];
  /** When the list was read, on the clock of the control plane, as `lastSeen` is. */
  observedAt: string;
  /** How many turns the servers that report in run at once; null when one has not said. */
  turnsAtOnce: number | null;
  /** The server behind each host id. */
  names: Map<string, ServerName>;
}

function latest(times: (string | null | undefined)[]): string | null {
  const known = times.filter((time): time is string => Boolean(time));
  return known.length > 0
    ? known.reduce((one, two) => (Date.parse(two) > Date.parse(one) ? two : one))
    : null;
}

export function overviewServers(
  inventory: ComputeServerSnapshot,
  { pool }: RunnerPoolRead,
): OverviewServers {
  const allocations = new Map(inventory.allocations.map((item) => [item.id, item]));
  const list = currentServers(inventory, serverInventory(pool.hosts, pool.execution_profile)).map(
    (server) => {
      const allocation = allocations.get(server.key) ?? null;
      const hosts = allocation
        ? allocationHosts(allocation, inventory)
        : inventory.hosts.filter(({ host }) => host === server.key);
      return {
        ...server,
        allocation,
        lastSeen: latest(hosts.map((host) => host.last_heartbeat_at)),
        href: allocation ? serverHref(allocation.id) : SERVERS_HREF,
      };
    },
  );
  const limits = pool.hosts.filter(isReporting).map((host) => concurrencyFacts(host).enforced);
  return {
    list,
    names: serverNames(inventory),
    observedAt: inventory.observed_at,
    turnsAtOnce: limits.reduce<number | null>(
      (sum, limit) => (sum === null || limit === null ? null : sum + limit),
      0,
    ),
  };
}
