// Which servers the inventory lists and how each one's status reads, for the
// Servers page's inventory and the admin Overview's server card, so the two
// name the same servers in the same words.

import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeAllocation, ComputeOperation, ComputeServerSnapshot } from '@/lib/api/compute';

import { elapsedSince, neverCreated } from './compute-ui';
import { hostStatusLabel, isPaused } from './format';
import type { HostState } from './hostState';

type ServerHost = ComputeServerSnapshot['hosts'][number];
/** A host the inventory sent, or one the pool lists from before the inventory was read. */
export type InventoryHost = Pick<
  ServerHost,
  'host' | 'status' | 'retained_groups' | 'allocation_id' | 'compute_node_id'
> &
  Partial<ServerHost & HostState & Pick<AgentRunnerHost, 'new_sandbox_error'>>;

/** What the status of a host is told from. */
type HostStatus = Pick<InventoryHost, 'status' | 'allows_new_groups' | 'new_sandbox_error'> &
  Partial<HostState>;

/** How many sandboxes the Sandboxes page lists as running and as stopped. */
export interface SandboxCount {
  running: number;
  stopped: number;
}

/** Null while one of them is known from the pool alone, which does not count them. */
export function sandboxesOn(hosts: InventoryHost[]): SandboxCount | null {
  const total = { running: 0, stopped: 0 };
  for (const { running_sandboxes: running, stopped_sandboxes: stopped } of hosts) {
    if (running === undefined || stopped === undefined) return null;
    total.running += running;
    total.stopped += stopped;
  }
  return total;
}

/** A physical server the host pool groups its enrollments into. */
export interface ComputeServerGroup {
  name: string;
  host?: { host: string };
  members: ({ host: string; status?: string } & Partial<
    Pick<AgentRunnerHost, 'new_sandbox_error'>
  >)[];
}

/** A server added by hand, with every enrollment the pool groups under its name. */
export type ExistingServer = InventoryHost & { name: string; members: InventoryHost[] };

export function isTerminalAllocation(allocation: ComputeAllocation): boolean {
  return allocation.state === 'terminated' || allocation.state === 'absent';
}

const STOPPED_CREATION: Partial<Record<ComputeOperation['state'], string>> = {
  failed: 'stopped',
  blocked: 'stopped',
  unknown: 'unconfirmed',
};

/** Whether an operation goes on no more without an administrator. */
export const needsAttention = ({ state }: Pick<ComputeOperation, 'state'>) =>
  STOPPED_CREATION[state] !== undefined;

type Creation = NonNullable<ComputeAllocation['creation']>;

/**
 * The creation of a server once it goes on no more without an administrator, for as long as no
 * host there takes sandboxes. A host is listed from before the agent is installed, and may report
 * before the last checks of a setup.
 */
export function stoppedCreation(
  { creation }: ComputeAllocation,
  hosts: InventoryHost[],
): Creation | null {
  if (!creation || !needsAttention(creation)) return null;
  // One that is short of room for now has been set up all the same.
  return hosts.some(allowsNewSandboxes) ? null : creation;
}

/** What it did, of which its status, what is wrong with it and what can be done speak. */
export const creationName = ({ kind }: { kind: string }) =>
  kind === 'import' ? 'Import' : 'Setup';

/** As a status and as the start of a sentence: “Setup stopped”. */
export const creationStatus = (creation: Creation) =>
  `${creationName(creation)} ${STOPPED_CREATION[creation.state]}`;

/** What an administrator can do about the creation of a server that stopped. */
export function creationAdvice({ nodes }: ComputeAllocation, creation: Creation): string {
  const { kind, state, can_retry: canRetry, blocked_reasons: reasons } = creation;
  if (state === 'unknown' && kind !== 'import')
    return 'A machine may exist at the provider: look at the operation before you remove the server.';
  if (!canRetry) return 'Remove the server.';
  const again = `etry the ${creationName(creation).toLowerCase()}`;
  if (reasons.length === 0) return `R${again}, or remove the server.`;
  // Without a machine the reason is at the provider or in the settings.
  return nodes.length > 0
    ? `Fix the server, then r${again}.`
    : `R${again} once the reason is dealt with, or remove the server.`;
}

/** The provider has not reported it ready so far. */
const isUnread = ({ state, observed_at }: ComputeAllocation) =>
  state === 'pending' || (state === 'unknown' && !observed_at);

/** Still being created. */
export function isBeingCreated(allocation: ComputeAllocation, hosts: InventoryHost[]): boolean {
  if (allocation.desired_state === 'absent' || stoppedCreation(allocation, hosts)) return false;
  return isUnread(allocation);
}

/** What an administrator should know of a server beside its status, and what can be done. */
export function serverWarning(
  allocation: ComputeAllocation,
  hosts: InventoryHost[],
): string | undefined {
  const creation = stoppedCreation(allocation, hosts);
  if (!creation) return allocation.blocked_reasons[0]?.message;
  const [reason] = creation.blocked_reasons;
  const why = (reason ?? creation).message.trim().replace(/([^.!?])$/, '$1.');
  return `${why} ${creationAdvice(allocation, creation)}`.trim();
}

/** Whether a host is up and new sandboxes may be sent to it. */
const allowsNewSandboxes = (host: HostStatus) =>
  host.status === 'online' && host.allows_new_groups !== false;

/** Whether a host is up and takes new sandboxes: it refuses them itself while short of room. */
export function takesNewSandboxes(host: HostStatus): boolean {
  return allowsNewSandboxes(host) && !host.new_sandbox_error?.trim();
}

/** A managed server's status, from its provider state and its hosts. */
export function serverStatus(allocation: ComputeAllocation, hosts: InventoryHost[]): string {
  if (allocation.state === 'absent')
    return neverCreated(allocation) ? 'Not created' : 'Disconnected';
  if (allocation.state === 'terminated') return 'Released';
  const stopped = stoppedCreation(allocation, hosts);
  if (stopped) return creationStatus(stopped);
  // Whether the release goes on is known from the operations alone.
  if (allocation.desired_state === 'absent' && isUnread(allocation)) return 'Release requested';
  if (isBeingCreated(allocation, hosts))
    return allocation.created_at
      ? `Creating · started ${elapsedSince(allocation.created_at)} ago`
      : 'Creating';
  if (allocation.state !== 'ready') return allocation.state.replaceAll('_', ' ');
  return hostsStatus(hosts);
}

/** The status of a machine, or of several together, from the hosts on it. */
export function hostsStatus(hosts: HostStatus[]): string {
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

/** What a managed server is found by: the names at its provider and the IDs of its hosts too. */
export const allocationWords = ({ name, external_id, nodes }: ComputeAllocation) =>
  [name, external_id, ...nodes.flatMap((node) => [node.name, ...node.hosts])].join(' ');

/** What a server added by hand is found by. */
export const existingServerWords = ({ name, members }: ExistingServer) =>
  [name, ...members.map(({ host }) => host)].join(' ');

/** An existing server's status, from its representative enrollment. */
export function existingServerStatus(host: InventoryHost): string {
  return host.status === 'online' && !takesNewSandboxes(host)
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
        new_sandbox_error: member.new_sandbox_error,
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
  /** What a search finds it by. */
  words: string;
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
      words: allocationWords(allocation),
    })),
    ...existingServersInUse(current, inventory, serverGroups).map((server) => ({
      key: server.host,
      name: server.name,
      status: existingServerStatus(server),
      expiresAt: null,
      words: existingServerWords(server),
    })),
  ];
}
