// What state a host is in, in one place for every page that names it. Two reads tell of it: the
// pool of hosts and the inventory of servers, read at different times, and either may fail. Both
// call a host that has gone silent online until the control plane's next pass over the hosts.

import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeServerSnapshot } from '@/lib/api/compute';

/** Three missed heartbeats, after which the control plane calls a host offline as well. */
export const SILENT_AFTER_MS = 90_000;

/** The states that the control plane ends for a silent host. One held from new turns keeps its. */
const ENDED_BY_SILENCE = new Set(['online', 'enrolling']);

export interface HostState {
  status: string;
  drain_fence_active: boolean;
  removal_pending: boolean;
  /** When it last reported, as far as either read knows. */
  last_heartbeat_at: string | null;
  /** How long it had said nothing when it was read; null while it reports. */
  silentMs: number | null;
}

/** A host of the pool, in the state that both reads together give it. */
export type KnownHost = AgentRunnerHost & HostState;

/** The inventory, with its hosts in the state that both reads together give them. */
interface KnownServers extends ComputeServerSnapshot {
  hosts: (ComputeServerSnapshot['hosts'][number] & HostState)[];
}

/** What one read says of a host, and when the control plane answered it. */
interface Told {
  host: Omit<HostState, 'silentMs'>;
  at: number;
}

function heardAt(told: Told[]): string | null {
  return told
    .map(({ host }) => host.last_heartbeat_at)
    .reduce(
      (last, next) => (Date.parse(next ?? '') > (Date.parse(last ?? '') || 0) ? next : last),
      null,
    );
}

/** The state that the newest of these reads gives, and with no time known the first. */
function stateOf(told: [Told, ...Told[]]): HostState {
  const { host, at } = told.reduce((newest, next) => (next.at > newest.at ? next : newest));
  const { status, drain_fence_active, removal_pending } = host;
  const last_heartbeat_at = heardAt(told);
  const silent = at - Date.parse(last_heartbeat_at ?? '');
  const silentMs = silent > SILENT_AFTER_MS ? silent : null;
  return {
    status: silentMs !== null && ENDED_BY_SILENCE.has(status) ? 'offline' : status,
    drain_fence_active,
    removal_pending,
    last_heartbeat_at,
    silentMs,
  };
}

/** The hosts of the pool, each in the state that the newer of the two reads gives it. */
export function knownHosts(
  pool: { hosts: AgentRunnerHost[]; observedAt: string | null },
  inventory: ComputeServerSnapshot | null,
): KnownHost[] {
  const listed = new Map(inventory?.hosts.map((host) => [host.host, host]));
  const poolAt = Date.parse(pool.observedAt ?? '');
  const inventoryAt = Date.parse(inventory?.observed_at ?? '');
  return pool.hosts.map((host) => {
    const other = listed.get(host.host);
    const told: [Told, ...Told[]] = [{ host, at: poolAt }];
    if (other) told.push({ host: other, at: inventoryAt });
    return { ...host, ...stateOf(told) };
  });
}

/** The inventory, with the state that `hosts` have of each host in it. */
export function withPool(inventory: ComputeServerSnapshot, hosts: KnownHost[]): KnownServers {
  const known = new Map(hosts.map((host) => [host.host, host]));
  const at = Date.parse(inventory.observed_at);
  return {
    ...inventory,
    hosts: inventory.hosts.map((host) => {
      const { status, drain_fence_active, removal_pending, last_heartbeat_at, silentMs } =
        known.get(host.host) ?? stateOf([{ host, at }]);
      return {
        ...host,
        status,
        drain_fence_active,
        removal_pending,
        last_heartbeat_at,
        silentMs,
      };
    }),
  };
}
