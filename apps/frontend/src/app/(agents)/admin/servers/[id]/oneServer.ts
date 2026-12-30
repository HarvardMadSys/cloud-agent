import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeAllocation, ComputeServerSnapshot } from '@/lib/api/compute';

import { serverInventory } from '../../hosts/format';
import {
  allocationHosts,
  existingServers,
  existingServerStatus,
  isTerminalAllocation,
  serverStatus,
  type ComputeServerGroup,
} from '../../hosts/serverStatus';

/** A server as the list names it: one the control plane manages, or one added by hand. */
export interface OneServer {
  /** What its address names it by. */
  id: string;
  name: string;
  /** What is known of it apart from its hosts; null for one added by hand. */
  allocation: ComputeAllocation | null;
  hosts: string[];
  status: () => string;
}

/**
 * The inventory with each host's state as the pool has it, which an action on the host answers
 * with: the page never shows two states of one host.
 */
export function withPool(
  inventory: ComputeServerSnapshot | null,
  hosts: AgentRunnerHost[],
): ComputeServerSnapshot | null {
  if (inventory === null) return null;
  const pooled = new Map(hosts.map((host) => [host.host, host]));
  return {
    ...inventory,
    hosts: inventory.hosts.map((host) => {
      const { status, drain_fence_active, removal_pending } = pooled.get(host.host) ?? host;
      return { ...host, status, drain_fence_active, removal_pending };
    }),
  };
}

function managed(
  allocation: ComputeAllocation,
  inventory: ComputeServerSnapshot | null,
): OneServer {
  const hosts = allocationHosts(allocation, inventory);
  return {
    id: allocation.id,
    name: allocation.name,
    allocation,
    hosts: [
      ...new Set([
        ...allocation.nodes.flatMap((node) => node.hosts),
        ...hosts.map((host) => host.host),
      ]),
    ],
    status: () => serverStatus(allocation, hosts),
  };
}

/** The server an address names by its own id, by one of its hosts, or by its name. */
export function findServer(
  id: string,
  inventory: ComputeServerSnapshot | null,
  serverGroups: ComputeServerGroup[] | undefined,
): OneServer | null {
  const allocations = inventory?.allocations ?? [];
  const current = allocations.filter((allocation) => !isTerminalAllocation(allocation));
  const runs = (allocation: ComputeAllocation) => managed(allocation, inventory).hosts.includes(id);
  const allocation =
    allocations.find((item) => item.id === id) ?? current.find(runs) ?? allocations.find(runs);
  if (allocation) return managed(allocation, inventory);
  const existing = existingServers(current, inventory, serverGroups);
  const server =
    existing.find((item) => item.members.some((member) => member.host === id)) ??
    existing.find((item) => item.name === id);
  if (!server) {
    // The machine's own name, which the pool knows and a managed server has another for.
    const machine = serverGroups?.find((group) => group.name === id)?.members ?? [];
    const owner = current.find((item) =>
      machine.some(({ host }) => managed(item, inventory).hosts.includes(host)),
    );
    return owner ? managed(owner, inventory) : null;
  }
  return {
    id: server.host,
    name: server.name,
    allocation: null,
    hosts: server.members.map((member) => member.host),
    status: () => existingServerStatus(server),
  };
}

/**
 * What to find a server by: its address, or once it was `before` on the page, what else it is known
 * by. The host that the address names may be forgotten while the server has others.
 */
export function namesOf(id: string, before: OneServer | null, hosts: AgentRunnerHost[]): string[] {
  if (before === null) return [id];
  if (before.allocation) return [id, before.id];
  const left = before.hosts.filter((name) => hosts.some(({ host }) => host === name));
  // The inventory may still have a host that the pool has forgotten, as a server of its own.
  return left.includes(id) ? [id, ...left, before.name] : [...left, id, before.name];
}

/** Whether there is anything to say of a lease: when it ends, or how it is renewed. */
export const hasLease = (allocation: ComputeAllocation | null): boolean =>
  allocation !== null &&
  (allocation.expires_at !== null ||
    allocation.allowed_actions.some((action) => action === 'policy' || action === 'extend'));

export type ServerNode = ReturnType<typeof serverInventory>[number] & { host: AgentRunnerHost };

/**
 * The machines of a server that take turns or could, each by the host new work goes to. Several
 * hosts of one machine are one node; a removed host is none.
 */
export function serverNodes(
  server: OneServer,
  hosts: AgentRunnerHost[],
  profile: string,
): ServerNode[] {
  return serverInventory(
    hosts.filter((host) => server.hosts.includes(host.host)),
    profile,
  ).filter((node): node is ServerNode => Boolean(node.host) && node.host.status !== 'disabled');
}
