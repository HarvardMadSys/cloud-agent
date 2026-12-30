// The servers as the Overview's lines, figures and leases take them, from the two answers that
// every other page names servers by.

import type { ComputeAllocation, ComputeServerSnapshot } from '@/lib/api/compute';
import { serverNames, type ServerName } from '@/lib/api/serverNames';

import { serverInventory } from '../hosts/format';
import { knownHosts, withPool } from '../hosts/hostState';
import { turnsAtOnce } from '../hosts/serverLoad';
import {
  allocationHosts,
  currentServers,
  stoppedCreation,
  type ServerSummary,
} from '../hosts/serverStatus';
import type { RunnerPoolRead } from '../reads/servers';
import { serverHref } from '../serverName';

export interface OverviewServer extends ServerSummary {
  /** Null for a server added by hand. */
  allocation: ComputeAllocation | null;
  /** Its creation, where that stopped before anything reported from the server. */
  creation: ComputeAllocation['creation'];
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
  read: ComputeServerSnapshot,
  { pool }: RunnerPoolRead,
): OverviewServers {
  const known = knownHosts({ hosts: pool.hosts, observedAt: pool.observed_at }, read);
  const inventory = withPool(read, known);
  const allocations = new Map(inventory.allocations.map((item) => [item.id, item]));
  const list = currentServers(inventory, serverInventory(known, pool.execution_profile)).map(
    (server) => {
      const allocation = allocations.get(server.key) ?? null;
      const hosts = allocation
        ? allocationHosts(allocation, inventory)
        : inventory.hosts.filter(({ host }) => host === server.key);
      return {
        ...server,
        allocation,
        creation: allocation && stoppedCreation(allocation, hosts),
        lastSeen: latest(hosts.map((host) => host.last_heartbeat_at)),
        href: serverHref(server.key),
      };
    },
  );
  return {
    list,
    names: serverNames(inventory),
    observedAt: inventory.observed_at,
    turnsAtOnce: turnsAtOnce(known),
  };
}
