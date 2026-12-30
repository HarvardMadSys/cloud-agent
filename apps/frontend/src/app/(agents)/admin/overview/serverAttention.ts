// The lines of "Needs attention" about servers: one that does not answer, a server operation that
// stopped or stands still, and a lease that ends without being renewed. A server has one line for
// each of these at most.

import type { ComputeOperation } from '@/lib/api/compute';

import { STALE_AFTER_HOURS } from '../audit/describe';
import { SERVERS_HREF, serverHref } from '../serverName';
import { namesOf, oneOrAll, type AttentionItem } from './attentionItem';
import { DAY_MS, HOUR_MS, LEASE_SOON_MS, spanOf, spanSince } from './present';
import type { OverviewServer, OverviewServers } from './servers';

const REFUSED = new Set(['failed', 'blocked']);
const STOPPED = new Set([...REFUSED, 'unknown']);
const IN_PROGRESS = new Set(['pending', 'running', 'waiting']);

/** What an operation does, as the start of a sentence that the server's name goes on. */
const DOING: Record<string, string> = {
  acquire: 'Adding',
  import: 'Importing',
  upgrade: 'Updating',
  rotate: 'Replacing',
  retire: 'Releasing',
  discard: 'Removing',
  inspect: 'Checking',
  extend: 'Renewing the lease of',
};

const nameOf = ({ name }: OverviewServer) => name;

/**
 * The newest operation of each kind on one server, without those that a later one made up for.
 * The API lists them newest first.
 */
function standing(server: OverviewServer, operations: ComputeOperation[]): ComputeOperation[] {
  const kinds = new Set<string>();
  const newest: ComputeOperation[] = [];
  for (const operation of operations) {
    if (operation.allocation_id !== server.key || kinds.has(operation.kind)) continue;
    kinds.add(operation.kind);
    newest.push(operation);
    // The server was made anew, or its agent was, and what went wrong before is over.
    if (operation.state === 'succeeded' && ['rotate', 'upgrade'].includes(operation.kind)) break;
  }
  return newest;
}

/** A refusal is said with the lease, and a server that is offline cannot be checked. */
function ownLine(operation: ComputeOperation, server: OverviewServer): boolean {
  if (operation.kind === 'extend') return !REFUSED.has(operation.state);
  return operation.kind !== 'inspect' || server.status !== 'offline';
}

function operationItem(
  operation: ComputeOperation,
  server: OverviewServer,
  now: number,
): AttentionItem | null {
  const doing = `${DOING[operation.kind] ?? 'Changing'} ${server.name}`;
  const item = {
    key: `operation:${operation.id}`,
    tone: 'warning' as const,
    detail: operation.message || undefined,
    action: 'Open' as const,
    href: server.href,
  };
  if (operation.state === 'unknown') return { ...item, text: `${doing} may not have finished` };
  if (STOPPED.has(operation.state)) return { ...item, tone: 'error', text: `${doing} stopped` };
  if (!isStuck(operation, now)) return null;
  const still = now - Date.parse(operation.updated_at);
  return { ...item, text: `${doing} has not moved for ${spanOf(still)}` };
}

/** Not a fault: an administrator asked for it, or it is on its way. */
const EXPECTED = /^(online|paused|updating|removing|enrolling|creating)( · .*)?$/i;

const STATE_WORDS: Record<string, { text: string; error?: boolean }> = {
  offline: { text: 'is offline', error: true },
  failed: { text: 'has failed', error: true },
  'partly online': { text: 'is partly online' },
  'awaiting agent': { text: 'is waiting for its agent' },
  'no compatible agent': { text: 'has no compatible agent' },
  'not accepting new sandboxes': { text: 'takes no new sandboxes' },
};

function stateItem(server: OverviewServer, observedAt: number): AttentionItem {
  const status = server.status.toLowerCase();
  const words = STATE_WORDS[status] ?? { text: `is ${status}` };
  const silent = status === 'offline' ? spanSince(server.lastSeen, observedAt) : null;
  return {
    key: `server:${server.key}`,
    tone: words.error ? 'error' : 'warning',
    text: `Server ${server.name} ${words.text}`,
    detail: silent ? `No answer for ${silent}` : undefined,
    action: 'Open',
    href: server.href,
  };
}

function stateItems(servers: OverviewServer[], observedAt: number): AttentionItem[] {
  const offline = servers.filter(({ status }) => status === 'offline');
  const others = servers.filter(({ status }) => status !== 'offline' && !EXPECTED.test(status));
  const all = (tone: 'error' | 'warning', what: string) => (down: OverviewServer[]) => ({
    key: `servers:${tone}`,
    tone,
    text: `${down.length} servers ${what}`,
    detail: namesOf(down.map(nameOf)),
    action: 'Open' as const,
    href: SERVERS_HREF,
  });
  const each = (server: OverviewServer) => stateItem(server, observedAt);
  return [
    ...oneOrAll(offline, each, all('error', 'are offline')),
    ...oneOrAll(others, each, all('warning', 'are not fully online')),
  ];
}

/**
 * The last renewal of the lease as it is now. An automatic one names the end it was asked at
 * (`renew:<server>:<end>:…`), and a lease that has moved since was renewed another way.
 */
function lastRenewal(
  server: OverviewServer,
  operations: ComputeOperation[],
): ComputeOperation | null {
  const extend = operations.find(
    ({ allocation_id, kind }) => allocation_id === server.key && kind === 'extend',
  );
  if (!extend) return null;
  const [by, , end] = extend.request_id.split(':');
  if (by !== 'renew') return extend;
  return Number(end) === Math.floor(Date.parse(server.expiresAt ?? '') / 1000) ? extend : null;
}

/** Whether an operation that is not over has not moved for so long that it may be stuck. */
const isStuck = ({ state, updated_at }: ComputeOperation, now: number) =>
  IN_PROGRESS.has(state) && now - Date.parse(updated_at) >= STALE_AFTER_HOURS * HOUR_MS;

/** Whether the control plane renews the lease, or replaces the server before it ends. */
function renewsItself({ allocation }: OverviewServer): boolean {
  if (allocation?.management_mode !== 'manage') return false;
  return Boolean(allocation.policy.enabled || allocation.rotation.enabled);
}

/** What becomes of a server's lease when it ends. */
export type LeaseOutlook = 'refused' | 'renews' | 'unclear' | 'ends' | 'released';

export function leaseOutlook(
  server: OverviewServer,
  operations: ComputeOperation[],
  now: number,
): LeaseOutlook {
  if (server.allocation?.desired_state === 'absent') return 'released';
  const renewal = lastRenewal(server, operations);
  if (renewal && REFUSED.has(renewal.state)) return 'refused';
  if (!renewsItself(server)) return 'ends';
  const inDoubt = renewal && (renewal.state === 'unknown' || isStuck(renewal, now));
  // One that has ended was not renewed, as far as anyone has read.
  return inDoubt || Date.parse(server.expiresAt ?? '') <= now ? 'unclear' : 'renews';
}

/** Whether someone has to act on a lease that has `left` to run. */
export function leaseNeedsAttention(outlook: LeaseOutlook, left: number): boolean {
  return outlook === 'refused' || (outlook === 'ends' && left <= LEASE_SOON_MS);
}

function leaseItem(
  server: OverviewServer,
  operations: ComputeOperation[],
  now: number,
): AttentionItem | null {
  const left = Date.parse(server.expiresAt ?? '') - now;
  const outlook = leaseOutlook(server, operations, now);
  if (!Number.isFinite(left) || !leaseNeedsAttention(outlook, left)) return null;
  return {
    key: `lease:${server.key}`,
    tone: left < DAY_MS ? 'error' : 'warning',
    text: `Lease of ${server.name} ${left > 0 ? `ends in ${spanOf(left)}` : 'has ended'}`,
    detail: outlook === 'refused' ? 'Renewal was refused' : 'Not renewed automatically',
    action: 'Open',
    href: serverHref(server.key, 'lease'),
  };
}

function leaseItems(
  servers: OverviewServer[],
  operations: ComputeOperation[],
  now: number,
): AttentionItem[] {
  const ending = servers
    .map((server) => ({ server, item: leaseItem(server, operations, now) }))
    .filter(
      (entry): entry is { server: OverviewServer; item: AttentionItem } => entry.item !== null,
    )
    .sort((a, b) => Date.parse(a.server.expiresAt ?? '') - Date.parse(b.server.expiresAt ?? ''));
  return oneOrAll(
    ending,
    ({ item }) => item,
    (all) => ({
      key: 'leases',
      tone: all.some(({ item }) => item.tone === 'error') ? 'error' : 'warning',
      text: `The leases of ${all.length} servers end soon`,
      detail: namesOf(all.map(({ server }) => server.name)),
      action: 'Open',
      href: SERVERS_HREF,
    }),
  );
}

export function serverItems(
  { list, observedAt }: OverviewServers,
  operations: ComputeOperation[],
  now: number,
): AttentionItem[] {
  const explained = new Set<string>();
  const stopped = list.flatMap((server) =>
    standing(server, operations).flatMap((operation) => {
      const item = ownLine(operation, server) ? operationItem(operation, server, now) : null;
      if (item) explained.add(server.key);
      return item ? [item] : [];
    }),
  );
  // Why a server has not come up is said once, by the operation that stopped.
  const unexplained = list.filter(({ key, status }) => status === 'offline' || !explained.has(key));
  return [
    ...stateItems(unexplained, Date.parse(observedAt)),
    ...stopped,
    ...leaseItems(list, operations, now),
  ];
}
