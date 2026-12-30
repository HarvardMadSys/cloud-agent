// The lines of "Needs attention" about servers: one that does not answer, a server operation that
// stopped or stands still, and a lease that ends without being renewed. A server has one line for
// each of these at most. The leases that wait for the token of one account have one line together.
// Auto-scaling has one while its controller does not look at the servers, and one while it is
// stopped until an administrator acts.

import type { CloudLabAutoscalingSnapshot, ComputeOperation } from '@/lib/api/compute';

import { failedServers, looks, needsTokenOf, waitsFor } from '../hosts/autoscalingWords';
import {
  leaseNeedsAttention,
  leaseOutlook,
  tokenNeededAt,
  type LeaseOutlook,
} from '../hosts/lease';
import { hasStopped, isStuck } from '../hosts/operationWords';
import { AUTO_SCALING_HREF, SERVERS_HREF, serverHref } from '../serverName';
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

type Creation = NonNullable<OverviewServer['creation']>;
/** An operation, or what a server tells itself of its creation. */
type Standing = ComputeOperation | Creation;

/**
 * The newest operation of each kind on one server, without those that a later one made up for.
 * The API lists them newest first. The server tells of a creation that stopped before they are
 * read, and once their list is too short for it.
 */
function standing(server: OverviewServer, operations: ComputeOperation[]): Standing[] {
  const kinds = new Set<string>();
  const newest: ComputeOperation[] = [];
  for (const operation of operations) {
    if (operation.allocation_id !== server.key || kinds.has(operation.kind)) continue;
    kinds.add(operation.kind);
    newest.push(operation);
    // The server was made anew, or its agent was, and what went wrong before is over.
    if (operation.state === 'succeeded' && ['rotate', 'upgrade'].includes(operation.kind)) break;
  }
  const { creation } = server;
  return creation && !newest.some(({ id }) => id === creation.id) ? [...newest, creation] : newest;
}

/** A refusal is said with the lease, and a server that is offline cannot be checked. */
function ownLine(operation: Standing, server: OverviewServer): boolean {
  if (operation.kind === 'extend') return !hasStopped(operation);
  return operation.kind !== 'inspect' || server.status !== 'offline';
}

function operationItem(
  operation: Standing,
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
  if (hasStopped(operation)) return { ...item, tone: 'error', text: `${doing} stopped` };
  if (!('updated_at' in operation && isStuck(operation, now))) return null;
  const still = now - Date.parse(operation.updated_at);
  return { ...item, text: `${doing} has not moved for ${spanOf(still)}` };
}

/** The kinds of operations that stop the pool, by the first word of its blocker. */
const STOPS_POOL: Record<string, string[]> = {
  acquire: ['acquire'],
  failed: ['acquire'],
  retire: ['retire', 'discard'],
};

/** Whether the pool waits for an administrator because of this operation, and its line says so. */
function stopsPool(
  pool: CloudLabAutoscalingSnapshot | null,
  operation: Standing,
  { key }: OverviewServer,
): boolean {
  const { kind, state } = operation;
  if (!pool || waitsFor(pool) === null) return false;
  if (!hasStopped(operation) && state !== 'unknown') return false;
  const [stopped] = pool.runtime.blocker_code!.split('_');
  return (
    Boolean(STOPS_POOL[stopped]?.includes(kind)) &&
    pool.members.some((member) => member.allocation_id === key)
  );
}

/**
 * What stopped the pool: "Adding maple stopped: Docker is missing." These servers have no other
 * line, so it names the only one and counts several, which the drawer names.
 */
function poolStop(
  pool: CloudLabAutoscalingSnapshot,
  servers: OverviewServers | null,
  { operations, now }: { operations: ComputeOperation[]; now: number },
): string | undefined {
  const account = needsTokenOf(pool);
  if (account) return account;
  const stops = (servers?.list ?? []).flatMap((server) =>
    standing(server, operations)
      .filter((operation) => stopsPool(pool, operation, server))
      .flatMap((operation) => operationItem(operation, server, now) ?? []),
  );
  const last = pool.runtime.blocker_code === 'failed_servers' ? failedServers(pool).reason : '';
  const [only] = stops;
  if (stops.length === 1) return [only.text, only.detail || last].filter(Boolean).join(': ');
  if (last)
    return stops.length ? `Adding ${stops.length} servers stopped. The last: ${last}` : last;
  return namesOf(stops.map(({ text }) => text)) || undefined;
}

/** The lines of auto-scaling. A stop's is in place of those of the operations that caused it. */
export function poolItems(
  pool: CloudLabAutoscalingSnapshot,
  servers: OverviewServers | null,
  read: { operations: ComputeOperation[]; now: number },
): AttentionItem[] {
  const item = { action: 'Open' as const, href: AUTO_SCALING_HREF };
  const items: AttentionItem[] = [];
  if (pool.policy.enabled && !looks(pool)) {
    const since = spanSince(pool.runtime.observed_at, Date.parse(pool.observed_at));
    const last = since ? `last looked ${since} ago` : 'has not looked yet';
    const text = `Auto-scaling is not working: ${last}`;
    items.push({ ...item, key: 'auto-scaling:away', tone: 'error', text });
  }
  const why = waitsFor(pool);
  if (why !== null) {
    items.push({
      ...item,
      key: 'auto-scaling:stopped',
      tone: 'warning',
      text: `Auto-scaling is stopped: ${why.charAt(0).toLowerCase()}${why.slice(1)}`,
      detail: poolStop(pool, servers, read),
    });
  }
  return items;
}

/** Not a fault: an administrator asked for it, or it is on its way. */
const EXPECTED =
  /^(online|paused|updating|removing|release requested|enrolling|creating)( · .*)?$/i;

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

/** A name with its state in few words: "elm (setup stopped)". */
function withState({ name, status }: OverviewServer): string {
  const state = status.replace(/ · .*/, '').toLowerCase();
  return `${name} (${state === 'not accepting new sandboxes' ? 'no new sandboxes' : state})`;
}

/** How many servers a hint has a line for. */
const HINTED = 10;

/** Each with its whole state, also those that their line only counts. */
function statesOf(servers: OverviewServer[], observedAt: number): string {
  const lines = servers.slice(0, HINTED).map((server) => {
    const { detail } = stateItem(server, observedAt);
    return `${server.name}: ${server.status.toLowerCase()}${detail ? `, ${detail.toLowerCase()}` : ''}`;
  });
  const rest = servers.length - lines.length;
  return [...lines, ...(rest > 0 ? [`and ${rest} more`] : [])].join('\n');
}

function stateItems(servers: OverviewServer[], observedAt: number): AttentionItem[] {
  const offline = servers.filter(({ status }) => status === 'offline');
  const others = servers.filter(({ status }) => status !== 'offline' && !EXPECTED.test(status));
  const each = (server: OverviewServer) => stateItem(server, observedAt);
  const all = (
    down: OverviewServer[],
    line: Pick<AttentionItem, 'tone' | 'text' | 'detail'>,
  ): AttentionItem => ({
    ...line,
    key: `servers:${line.tone}`,
    hint: statesOf(down, observedAt),
    action: 'Open',
    href: SERVERS_HREF,
  });
  return [
    ...oneOrAll(offline, each, (down) =>
      all(down, {
        tone: 'error',
        text: `${down.length} servers are offline`,
        detail: namesOf(down.map(nameOf)),
      }),
    ),
    ...oneOrAll(others, each, (down) =>
      all(down, {
        tone: 'warning',
        text: `${down.length} servers are not fully online`,
        detail: namesOf(down.map(withState)),
      }),
    ),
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
  if (outlook === 'accountNeedsToken') return null;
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

const endOf = ({ expiresAt }: OverviewServer) => Date.parse(expiresAt ?? '') || Infinity;

/** The leases that are not renewed until their account has its token again, by account. */
function tokenItems(
  servers: OverviewServer[],
  operations: ComputeOperation[],
  now: number,
): AttentionItem[] {
  const waiting = new Map<string, OverviewServer[]>();
  for (const server of [...servers].sort((a, b) => endOf(a) - endOf(b))) {
    const { allocation } = server;
    if (!allocation || leaseOutlook(allocation, operations, now) !== 'accountNeedsToken') continue;
    const account = tokenNeededAt(allocation)!;
    waiting.set(account, [...(waiting.get(account) ?? []), server]);
  }
  return [...waiting].map(([href, leases]) => {
    const [first] = leases;
    const left = endOf(first) - now;
    const ends = left > 0 ? `ends in ${spanOf(left)}` : 'has ended';
    const one = leases.length === 1;
    const detail = [
      `${one ? 'Its' : 'Their'} CloudLab account needs its token again`,
      ...(one ? [] : [namesOf(leases.map(nameOf))]),
      ...(Number.isFinite(left) ? [one ? ends : `the first ${ends}`] : []),
    ];
    return {
      key: `token:${href}`,
      tone: left < DAY_MS ? 'error' : 'warning',
      text: one
        ? `The lease of ${first.name} is not renewed`
        : `The leases of ${leases.length} servers are not renewed`,
      detail: detail.join(' · '),
      action: 'Open',
      href,
    };
  });
}

export function serverItems(
  { list, observedAt }: OverviewServers,
  {
    operations,
    pool,
    now,
  }: {
    operations: ComputeOperation[];
    pool: CloudLabAutoscalingSnapshot | null;
    now: number;
  },
): AttentionItem[] {
  const explained = new Set<string>();
  const stopped = list.flatMap((server) =>
    standing(server, operations).flatMap((operation) => {
      const item = ownLine(operation, server) ? operationItem(operation, server, now) : null;
      if (item) explained.add(server.key);
      return item && !stopsPool(pool, operation, server) ? [item] : [];
    }),
  );
  // Why a server has not come up is said once, by the operation that stopped.
  const unexplained = list.filter(({ key, status }) => status === 'offline' || !explained.has(key));
  return [
    ...stateItems(unexplained, Date.parse(observedAt)),
    ...stopped,
    ...tokenItems(list, operations, now),
    ...leaseItems(list, operations, now),
  ];
}
