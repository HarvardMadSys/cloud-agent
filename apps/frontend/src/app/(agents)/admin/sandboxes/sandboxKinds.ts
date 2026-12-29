// What a running sandbox is doing, in the five kinds that the map draws and Activity filters by.

import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import type { SandboxObservation } from './present';

/** Whether a sandbox runs with nothing at work in it: no turn, and no file or terminal request. */
export function isIdle(sandbox: AdminSandbox): boolean {
  const busy = sandbox.active_attempt_count > 0 || sandbox.active_operation_count > 0;
  return sandbox.state === 'running' && !busy;
}

/** `silent` comes first: what a server said before it stopped answering may be over. */
export type SandboxKind = 'executing' | 'busy' | 'idle' | 'silent';

export type SandboxActivityFilter = 'all' | SandboxKind | 'incident';

export const ACTIVITIES: { value: SandboxActivityFilter; label: string }[] = [
  { value: 'all', label: 'Any activity' },
  { value: 'executing', label: 'Running a turn' },
  { value: 'busy', label: 'In use' },
  { value: 'idle', label: 'Idle' },
  { value: 'silent', label: 'Silent' },
  { value: 'incident', label: 'Incident' },
];

export function kindOf(sandbox: AdminSandbox, silent: boolean): SandboxKind {
  if (silent) return 'silent';
  if (sandbox.active_attempt_count > 0) return 'executing';
  return isIdle(sandbox) ? 'idle' : 'busy';
}

export function doesActivity(
  sandbox: AdminSandbox,
  activity: SandboxActivityFilter,
  silent: boolean,
): boolean {
  if (activity === 'all') return true;
  if (activity === 'incident') return Boolean(sandbox.last_incident);
  if (activity === 'silent' || silent) return activity === 'silent' && silent;
  if (activity === 'executing') return sandbox.active_attempt_count > 0;
  return sandbox.state === 'running' && kindOf(sandbox, false) === activity;
}

export interface MapServer {
  host: string;
  /** Those with an incident first, then by what they do, the longest idle first. */
  sandboxes: SandboxObservation[];
  counts: Record<SandboxKind, number>;
}

const ORDER: Record<SandboxKind, number> = { executing: 0, busy: 1, idle: 2, silent: 3 };

/** The running sandboxes by the host they are on. */
export function mapServers(
  running: SandboxObservation[],
  silent: ReadonlyMap<string, string>,
): Map<string, MapServer> {
  const servers = new Map<string, MapServer>();
  for (const row of running) {
    const { host } = row.sandbox;
    const server = servers.get(host) ?? {
      host,
      sandboxes: [],
      counts: { executing: 0, busy: 0, idle: 0, silent: 0 },
    };
    server.sandboxes.push(row);
    server.counts[kindOf(row.sandbox, silent.has(host))] += 1;
    servers.set(host, server);
  }
  for (const { host, sandboxes } of servers.values()) {
    const rank = ({ sandbox }: SandboxObservation) =>
      (sandbox.last_incident ? 0 : 4) + ORDER[kindOf(sandbox, silent.has(host))];
    const since = ({ sandbox }: SandboxObservation) => Date.parse(sandbox.last_activity_at) || 0;
    sandboxes.sort(
      (one, two) =>
        rank(one) - rank(two) ||
        since(one) - since(two) ||
        one.sandbox.id.localeCompare(two.sandbox.id),
    );
  }
  return servers;
}

/** The hosts with the most idle sandboxes first, which is where there is most to stop. */
export function byIdle(servers: Map<string, MapServer>): string[] {
  return [...servers.values()]
    .sort(
      (one, two) =>
        two.counts.idle - one.counts.idle ||
        two.sandboxes.length - one.sandboxes.length ||
        one.host.localeCompare(two.host),
    )
    .map(({ host }) => host);
}

/** The cells of a server that its `lines` hold, less two for `+76` where some do not fit. */
export function cellsShown(count: number, perLine: number, lines: number): number {
  const room = perLine * lines;
  return count > room ? Math.max(0, room - 2) : count;
}
