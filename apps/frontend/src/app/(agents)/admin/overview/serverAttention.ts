// The lines of "Needs attention" about servers: one that does not answer, a server operation that
// stopped or stands still, and a lease that ends without being renewed. A server has one line for
// each of these at most.

import type { ComputeOperation } from '@/lib/api/compute';

import { leaseNeedsAttention, leaseOutlook, type LeaseOutlook } from '../hosts/lease';
import { hasStopped, isStuck } from '../hosts/operationWords';
import { SERVERS_HREF, serverHref } from '../serverName';
import { namesOf, oneOrAll, type AttentionItem } from './attentionItem';
import { DAY_MS, spanOf, spanSince } from './present';
import type { OverviewServer, OverviewServers } from './servers';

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
  if (operation.kind === 'extend') return !hasStopped(operation);
  return operation.kind !== 'inspect' || server.status !== 'offline';
}

const doingWhat = ({ kind }: { kind: string }, server: OverviewServer) =>
  `${DOING[kind] ?? 'Changing'} ${server.name}`;

const lineOf = ({ id, message }: { id: string; message: string }, server: OverviewServer) => ({
  key: `operation:${id}`,
  tone: 'warning' as const,
  detail: message || undefined,
  action: 'Open' as const,
  href: server.href,
});

/** The line of an operation that goes on no more by itself. */
function stoppedItem(
  operation: Pick<ComputeOperation, 'id' | 'kind' | 'state' | 'message'>,
  server: OverviewServer,
): AttentionItem | null {
  const doing = doingWhat(operation, server);
  const item = lineOf(operation, server);
  if (operation.state === 'unknown') return { ...item, text: `${doing} may not have finished` };
  return hasStopped(operation) ? { ...item, tone: 'error', text: `${doing} stopped` } : null;
}

function operationItem(
  operation: ComputeOperation,
  server: OverviewServer,
  now: number,
): AttentionItem | null {
  const stopped = stoppedItem(operation, server);
  if (stopped || !isStuck(operation, now)) return stopped;
  const still = now - Date.parse(operation.updated_at);
  const text = `${doingWhat(operation, server)} has not moved for ${spanOf(still)}`;
  return { ...lineOf(operation, server), text };
}

/** The lines of a server's operations. Its stopped creation has one before they are read too. */
function operationItems(
  server: OverviewServer,
  operations: ComputeOperation[],
  now: number,
): AttentionItem[] {
  const items = standing(server, operations).map((operation) =>
    ownLine(operation, server) ? operationItem(operation, server, now) : null,
  );
  const creation = server.creation && stoppedItem(server.creation, server);
  if (creation && !items.some((item) => item?.key === creation.key)) items.push(creation);
  return items.filter((item): item is AttentionItem => item !== null);
}

/** Not a fault: an administrator asked for it, or it is on its way. */
const EXPECTED = /^(online|paused|updating|removing|releasing|enrolling|creating)( · .*)?$/i;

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

const NOT_RENEWED: Partial<Record<LeaseOutlook, string>> = {
  refused: 'Renewal was refused',
  accountRefused: 'Not renewed while the provider refuses its account',
  endUnknown: 'Not renewed until the provider confirms the end',
};

function leaseItem(
  server: OverviewServer,
  operations: ComputeOperation[],
  now: number,
): AttentionItem | null {
  if (!server.allocation) return null;
  const left = Date.parse(server.expiresAt ?? '') - now;
  const outlook = leaseOutlook(server.allocation, operations, now);
  if (!Number.isFinite(left) || !leaseNeedsAttention(outlook, left)) return null;
  return {
    key: `lease:${server.key}`,
    tone: left < DAY_MS ? 'error' : 'warning',
    text: `Lease of ${server.name} ${left > 0 ? `ends in ${spanOf(left)}` : 'has ended'}`,
    detail: (outlook && NOT_RENEWED[outlook]) ?? 'Not renewed automatically',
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
  const stopped = list.flatMap((server) => {
    const items = operationItems(server, operations, now);
    if (items.length > 0) explained.add(server.key);
    return items;
  });
  // Why a server has not come up is said once, by the operation that stopped.
  const unexplained = list.filter(({ key, status }) => status === 'offline' || !explained.has(key));
  return [
    ...stateItems(unexplained, Date.parse(observedAt)),
    ...stopped,
    ...leaseItems(list, operations, now),
  ];
}
