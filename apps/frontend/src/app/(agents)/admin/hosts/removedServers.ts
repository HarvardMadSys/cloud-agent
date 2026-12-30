import type { AdminAuditLogEntry, AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeAllocation, ComputeCatalog } from '@/lib/api/compute';

import { auditOutcome } from '../audit/describe';
import { neverCreated } from './compute-ui';
import { isTerminalAllocation } from './serverStatus';

/** A server out of use, whose record is still here. */
export type RemovedServer = { name: string; source: string } & (
  | { allocation: ComputeAllocation; host?: never }
  | { host: string; allocation?: never }
);

/** What a search finds it by: its names, and the IDs in its page's address and in the Audit log. */
function namesOf({ name, source, allocation }: RemovedServer): (string | null)[] {
  if (!allocation) return [name, source];
  const { id, external_id, nodes } = allocation;
  return [name, source, id, external_id, ...nodes.flatMap((node) => [node.name, ...node.hosts])];
}

/** Those that a search finds, by a name or by why they are out of use. */
export function matchingRemoved(
  servers: RemovedServer[],
  removals: AdminAuditLogEntry[],
  search: string,
): RemovedServer[] {
  const asked = search.trim().toLowerCase();
  return servers.filter((server) =>
    [...namesOf(server), endOf(server, removals).why].join(' ').toLowerCase().includes(asked),
  );
}

/** What its page's address names it by. */
export const removedServerId = (server: RemovedServer): string =>
  server.allocation ? server.allocation.id : server.host;

/** The servers that ended, and the hosts that were removed from the others. */
export function removedServers(
  allocations: ComputeAllocation[],
  hosts: AgentRunnerHost[],
  catalog: ComputeCatalog | null,
): RemovedServer[] {
  const ended = allocations.filter(isTerminalAllocation);
  // An ended server's hosts go with its record.
  const covered = new Set(ended.flatMap(({ nodes }) => nodes.flatMap((node) => node.hosts)));
  return [
    ...ended.map((allocation) => ({
      name: allocation.name,
      source:
        allocation.provider_id === 'existing_ssh'
          ? 'Own server'
          : (catalog?.providers.find(({ id }) => id === allocation.provider_id)?.label ??
            allocation.provider_id),
      allocation,
    })),
    ...hosts
      .filter(({ host, status }) => status === 'disabled' && !covered.has(host))
      .map(({ host }) => {
        const of = allocations.find(({ nodes }) => nodes.some((node) => node.hosts.includes(host)));
        return { name: host, source: of ? `Host of ${of.name}` : 'Own server', host };
      }),
  ];
}

/** Why a server is out of use, since when, and the change that did it, where the log has it. */
export function endOf(
  server: RemovedServer,
  removals: AdminAuditLogEntry[],
): { why: string; at: string | null; by: AdminAuditLogEntry | null } {
  const { allocation } = server;
  const type = allocation ? 'compute_server' : 'host';
  const id = removedServerId(server);
  const by =
    removals.find(
      (entry) =>
        entry.target_type === type &&
        entry.target_id === id &&
        !['refused', 'failed'].includes(auditOutcome(entry)),
    ) ?? null;
  const at = by?.created_at ?? null;
  if (!allocation) return { why: 'Removed', at, by };
  if (neverCreated(allocation))
    return { why: 'Never started', at: allocation.created_at, by: null };
  if (allocation.state === 'absent') return { why: 'Disconnected', at, by };
  const { expires_at, desired_state } = allocation;
  // Nobody asked for its release.
  if (!by && desired_state === 'present')
    return { why: expires_at ? 'Lease ended' : 'Ended', at: expires_at, by: null };
  return { why: 'Released', at, by };
}
