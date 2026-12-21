// What the admin Overview's cards say and where they lead. Each link opens
// the page where the administrator acts, narrowed to what the card counted,
// so the number on the card and the rows on that page agree.
//
// Separate from `page.tsx` because Next type-checks a page's exports, and
// tested directly rather than only through the rendered page.

import type { AdminAuditLogEntry } from '@/lib/api/admin';

import { remainingTime } from '../hosts/compute-ui';
import type { ServerSummary } from '../hosts/serverStatus';
import { urlFor } from '../usage/present';

const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;

/** The Users page's Waiting view. */
export const PENDING_HREF = '/admin/users?status=pending';

export const SERVERS_HREF = '/admin/hosts';

export const AUDIT_HREF = '/admin/audit';

/** The Usage page, which opens on the last 7 days. */
export const USAGE_HREF = '/admin/usage';

/** How many days back the top token users are counted. */
export const USAGE_DAYS = 7;

/** How long something has waited, in its largest whole unit: "10 days", "5 hours". */
export function waitedFor(since: string, now: number = Date.now()): string {
  const span = Math.max(0, now - Date.parse(since));
  if (!Number.isFinite(span)) return 'an unknown time';
  if (span >= DAY_MS) {
    const days = Math.floor(span / DAY_MS);
    return `${days} day${days === 1 ? '' : 's'}`;
  }
  if (span >= HOUR_MS) {
    const hours = Math.floor(span / HOUR_MS);
    return `${hours} hour${hours === 1 ? '' : 's'}`;
  }
  return 'less than an hour';
}

/** Activity's turns that failed in exactly the window the card counted. */
export function failedTurnsHref(window: { since: string; until: string }): string {
  const params = new URLSearchParams({
    level: 'turns',
    since: window.since,
    until: window.until,
    state: 'failed',
  });
  return `/admin/activity?${params}`;
}

/** Usage for exactly the window the card ranked. */
export function usageHref(window: { since: string; until: string }): string {
  return urlFor(USAGE_HREF, { since: window.since, until: window.until });
}

/** A lease's end as the server list says it: "147h 12m left", or "Deadline passed". */
export function leaseLeft(expiresAt: string): string {
  return remainingTime(expiresAt).replace(' remaining', ' left');
}

/** The servers whose lease ends first, soonest first. */
export function soonestLeases(servers: ServerSummary[], limit: number): ServerSummary[] {
  return servers
    .filter((server) => server.expiresAt !== null && Number.isFinite(Date.parse(server.expiresAt)))
    .sort((a, b) => Date.parse(a.expiresAt ?? '') - Date.parse(b.expiresAt ?? ''))
    .slice(0, limit);
}

/** Whether a server's status reads as online, in either of the two spellings the list uses. */
export function isOnline(server: ServerSummary): boolean {
  return server.status.toLowerCase() === 'online';
}

/**
 * The Audit log narrowed to what an event was about: the account it affected,
 * else the object it acted on, else the whole log.
 */
export function auditEventHref(entry: AdminAuditLogEntry): string {
  if (entry.target_user_id) {
    return `${AUDIT_HREF}?${new URLSearchParams({ user: entry.target_user_id })}`;
  }
  if (entry.target_type !== 'account' && entry.target_type !== 'unknown') {
    const params = new URLSearchParams({
      target_type: entry.target_type,
      target_id: entry.target_id,
    });
    return `${AUDIT_HREF}?${params}`;
  }
  return AUDIT_HREF;
}
