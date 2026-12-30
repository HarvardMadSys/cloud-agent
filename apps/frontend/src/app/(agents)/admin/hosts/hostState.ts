// What state a host is in, in one place for every page that names it. Two reads tell of it: the
// pool of hosts and the inventory of servers, read at different times, and either may fail. Both
// call a host that has gone silent online until the control plane's next pass over the hosts.

import type { AgentRunnerHost, AgentRunnerHostPool } from '@/lib/api/admin';
import type { ComputeServerSnapshot } from '@/lib/api/compute';

import { serverName } from '../serverName';

/** Three missed heartbeats, after which the control plane calls a host offline as well. */
export const SILENT_AFTER_MS = 90_000;

/** The states that the control plane ends for a silent host. One held from new turns keeps its. */
const ENDED_BY_SILENCE = new Set(['online', 'enrolling']);

export interface HostState {
  status: string;
  drain_fence_active: boolean;
  removal_pending: boolean;
  /** When it last reported. A host that registers again starts without a report. */
  last_heartbeat_at: string | null;
  /** How long it had said nothing when it was read; null while it reports. */
  silentMs: number | null;
}

/** A host of the pool, in the state that both reads together give it. */
export type KnownHost = AgentRunnerHost &
  HostState & {
    /** How long before the read that gives its state it reported or registered. */
    heardSecondsAgo: number;
  };

/** The inventory, with its hosts in the state that both reads together give them. */
export interface KnownServers extends ComputeServerSnapshot {
  hosts: (ComputeServerSnapshot['hosts'][number] &
    HostState &
    // Only the pool has it.
    Partial<Pick<AgentRunnerHost, 'new_sandbox_error'>>)[];
}

/** What one read says of a host, and when the control plane answered it. */
interface Told {
  host: Omit<HostState, 'silentMs'>;
  at: number;
}

/** The state that one read gives, by the last report that the same read knows of. */
function stateOf({ host, at }: Told): HostState {
  const { status, drain_fence_active, removal_pending, last_heartbeat_at } = host;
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

/** How long ago a host of the pool was heard of when the inventory, read after it, was read. */
function heardBefore(host: AgentRunnerHost, poolAt: number, { host: listed, at }: Told): number {
  if (listed.last_heartbeat_at !== null) return (at - Date.parse(listed.last_heartbeat_at)) / 1000;
  const since = (at - poolAt) / 1000;
  // Without a report now, and with one before, it has registered again between the reads.
  return host.last_heartbeat_at === null ? host.seconds_since_seen + since : since;
}

const nameOf = ({ host, labels }: AgentRunnerHost) => serverName(host, labels?.physical_host);

/** By the server's name, then by id, which is the pool's own order. */
const byName = (one: AgentRunnerHost, two: AgentRunnerHost) =>
  nameOf(one).localeCompare(nameOf(two), undefined, { numeric: true }) ||
  one.host.localeCompare(two.host, undefined, { numeric: true });

/**
 * The hosts of the pool in a lasting order, each in the state that the newer of the two reads gives
 * it, and the pool with no time known.
 */
export function knownHosts(
  pool: { hosts: AgentRunnerHost[]; observedAt: string | null },
  inventory: ComputeServerSnapshot | null,
): KnownHost[] {
  const listed = new Map(inventory?.hosts.map((host) => [host.host, host]));
  const poolAt = Date.parse(pool.observedAt ?? '');
  const inventoryAt = Date.parse(inventory?.observed_at ?? '');
  return [...pool.hosts].sort(byName).map((host) => {
    const other = listed.get(host.host);
    if (!other || !(inventoryAt > poolAt))
      return {
        ...host,
        ...stateOf({ host, at: poolAt }),
        heardSecondsAgo: host.seconds_since_seen,
      };
    const told = { host: other, at: inventoryAt };
    return { ...host, ...stateOf(told), heardSecondsAgo: heardBefore(host, poolAt, told) };
  });
}

/** The same for a page that reads the pool and no inventory. */
export const poolHosts = (pool: AgentRunnerHostPool): KnownHost[] =>
  knownHosts({ hosts: pool.hosts, observedAt: pool.observed_at ?? null }, null);

/** The inventory, with what `hosts` say of each host: its state, and if it is short of room. */
export function withPool(inventory: ComputeServerSnapshot, hosts: KnownHost[]): KnownServers {
  const known = new Map(hosts.map((host) => [host.host, host]));
  const at = Date.parse(inventory.observed_at);
  return {
    ...inventory,
    hosts: inventory.hosts.map((host) => {
      const { status, drain_fence_active, removal_pending, last_heartbeat_at, silentMs } =
        known.get(host.host) ?? stateOf({ host, at });
      return {
        ...host,
        status,
        drain_fence_active,
        removal_pending,
        last_heartbeat_at,
        silentMs,
        new_sandbox_error: known.get(host.host)?.new_sandbox_error,
      };
    }),
  };
}
