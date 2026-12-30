// Which servers the inventory lists and how each one's status reads, for the
// Servers page's inventory and the admin Overview's server card, so the two
// name the same servers in the same words.

import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeAllocation, ComputeServerSnapshot } from '@/lib/api/compute';

import { elapsedSince, neverCreated } from './compute-ui';
import { hostStatusLabel, isPaused } from './format';

type ServerHost = ComputeServerSnapshot['hosts'][number];
/** A host the inventory sent, or one the pool lists from before the inventory was read. */
export type InventoryHost = Pick<
  ServerHost,
  'host' | 'status' | 'retained_groups' | 'allocation_id' | 'compute_node_id'
> &
  Partial<ServerHost>;

/** A physical server the host pool groups its enrollments into. */
export interface ComputeServerGroup {
  name: string;
  host?: { host: string };
  members: { host: string; status?: string }[];
}

/** A server added by hand, with every enrollment the pool groups under its name. */
export type ExistingServer = InventoryHost & { name: string; members: InventoryHost[] };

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

export function isTerminalAllocation(allocation: ComputeAllocation): boolean {
  return allocation.state === 'terminated' || allocation.state === 'absent';
}

/** Still being created: the provider has not reported it ready yet. */
export function isBeingCreated({ state, observed_at }: ComputeAllocation): boolean {
  return state === 'pending' || (state === 'unknown' && !observed_at);
}

/** Whether a host is up and takes new sandboxes. */
export function takesNewSandboxes(host: InventoryHost): boolean {
  return host.status === 'online' && host.allows_new_groups !== false;
}

/** A managed server's status, from its provider state and its hosts. */
export function serverStatus(allocation: ComputeAllocation, hosts: InventoryHost[]): string {
  if (allocation.state === 'absent')
    return neverCreated(allocation) ? 'Not created' : 'Disconnected';
  if (allocation.state === 'terminated') return 'Released';
  if (isBeingCreated(allocation))
    return allocation.created_at
      ? `Creating · started ${elapsedSince(allocation.created_at)} ago`
      : 'Creating';
  if (allocation.state !== 'ready') return allocation.state.replaceAll('_', ' ');
  return hostsStatus(hosts);
}

/** The status of a machine, or of several together, from the hosts on it. */
export function hostsStatus(hosts: InventoryHost[]): string {
  if (hosts.length === 0) return 'Awaiting agent';
  if (hosts.every(takesNewSandboxes)) return 'Online';
  if (hosts.some(takesNewSandboxes)) return 'Partly online';
  if (hosts.some((host) => host.status === 'online')) return 'Not accepting new sandboxes';
  return hostStatusLabel(hosts.find(isPaused) ?? hosts[0]).replaceAll('_', ' ');
}

/** The inventory's hosts that run a managed server. */
export function allocationHosts(
  allocation: ComputeAllocation,
  inventory: ComputeServerSnapshot | null,
): InventoryHost[] {
  const hostIds = allocation.nodes.flatMap((node) => node.hosts);
  return (inventory?.hosts ?? []).filter(
    (host) => host.allocation_id === allocation.id || hostIds.includes(host.host),
  );
}

/** An existing server's status, from its representative enrollment. */
export function existingServerStatus(host: InventoryHost): string {
  return host.status === 'online' && host.allows_new_groups === false
    ? 'Not accepting new sandboxes'
    : hostStatusLabel(host);
}

/**
 * The servers added by hand: every host no current managed server runs,
 * grouped by the physical server the pool names, the others one each.
 */
export function existingServers(
  currentAllocations: ComputeAllocation[],
  inventory: ComputeServerSnapshot | null,
  serverGroups: ComputeServerGroup[] | undefined,
): ExistingServer[] {
  const linkedHosts = new Set(
    currentAllocations.flatMap((allocation) => allocation.nodes.flatMap((node) => node.hosts)),
  );
  const existingHosts: InventoryHost[] =
    inventory?.hosts.filter((host) => !host.allocation_id && !linkedHosts.has(host.host)) ??
    (serverGroups ?? []).flatMap((server) =>
      server.members.map((member) => ({
        host: member.host,
        status: member.status ?? 'unknown',
        retained_groups: 0,
        allocation_id: null,
        compute_node_id: null,
      })),
    );
  // Preserve the existing physical-server grouping for manually enrolled hosts.
  // Retained groups belong to every member, while actions target the representative.
  const groupedIds = new Set<string>();
  const servers: ExistingServer[] = (serverGroups ?? []).flatMap((server) => {
    const members = existingHosts.filter((host) =>
      server.members.some((member) => member.host === host.host),
    );
    if (!members.length) return [];
    members.forEach((host) => groupedIds.add(host.host));
    const representative = members.find((host) => host.host === server.host?.host) ?? members[0];
    return [
      {
        ...representative,
        name: server.name,
        members,
        status: server.host ? representative.status : 'No compatible agent',
        retained_groups: members.reduce((total, host) => total + host.retained_groups, 0),
      },
    ];
  });
  servers.push(
    ...existingHosts
      .filter((host) => !groupedIds.has(host.host))
      .map((host) => ({ ...host, name: host.host, members: [host] })),
  );
  return servers;
}

/** Taken out of use with all its hosts. Its records stay, under Removed. */
const isRemoved = ({ members }: ExistingServer) =>
  members.every(({ status }) => status === 'disabled');

/** `existingServers` without those removed. */
export function existingServersInUse(...asked: Parameters<typeof existingServers>) {
  return existingServers(...asked).filter((server) => !isRemoved(server));
}

/** One current server as a summary names it: its status, and its lease's end if it has one. */
export interface ServerSummary {
  key: string;
  name: string;
  status: string;
  /** When its lease ends; null for a server without one. */
  expiresAt: string | null;
}

/** Every current server the inventory lists, managed ones first, as the inventory reads them. */
export function currentServers(
  inventory: ComputeServerSnapshot,
  serverGroups: ComputeServerGroup[] | undefined,
): ServerSummary[] {
  const current = inventory.allocations.filter((allocation) => !isTerminalAllocation(allocation));
  return [
    ...current.map((allocation) => ({
      key: allocation.id,
      name: allocation.name,
      status: serverStatus(allocation, allocationHosts(allocation, inventory)),
      expiresAt: allocation.expires_at,
    })),
    ...existingServersInUse(current, inventory, serverGroups).map((server) => ({
      key: server.host,
      name: server.name,
      status: existingServerStatus(server),
      expiresAt: null,
    })),
  ];
}
