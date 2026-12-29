// Each link opens the page narrowed to what its card counted, so the number and the rows there
// agree. Not in `page.tsx`, because Next type-checks a page's exports.

import type { AdminAuditLogEntry } from '@/lib/api/admin';

import type { ServerSummary } from '../hosts/serverStatus';
import { countOf } from '../shared';
import { usageQuery } from '../usage/present';

const MINUTE_MS = 60_000;
export const HOUR_MS = 60 * MINUTE_MS;
export const DAY_MS = 24 * HOUR_MS;

export const PENDING_HREF = '/admin/users?status=pending';

export const AUDIT_HREF = '/admin/audit';

export const USAGE_HREF = '/admin/usage';

export const USAGE_DAYS = 7;

/** A lease that ends within this is called out. */
export const LEASE_SOON_MS = 3 * DAY_MS;

/** "5 days", "31 hours" or "42 minutes": whole units, and days from two of them. */
export function spanOf(ms: number): string {
  if (ms >= 2 * DAY_MS) return countOf(Math.floor(ms / DAY_MS), 'day', 'days');
  if (ms >= HOUR_MS) return countOf(Math.floor(ms / HOUR_MS), 'hour', 'hours');
  if (ms >= MINUTE_MS) return countOf(Math.floor(ms / MINUTE_MS), 'minute', 'minutes');
  return 'less than a minute';
}

export function waitedFor(since: string, now: number = Date.now()): string {
  const span = Math.max(0, now - Date.parse(since));
  if (!Number.isFinite(span)) return 'an unknown time';
  if (span >= DAY_MS) {
    return countOf(Math.floor(span / DAY_MS), 'day', 'days');
  }
  if (span >= HOUR_MS) {
    return countOf(Math.floor(span / HOUR_MS), 'hour', 'hours');
  }
  return 'less than an hour';
}

export function failedTurnsHref(window: { since: string; until: string }): string {
  const params = new URLSearchParams({
    level: 'turns',
    since: window.since,
    until: window.until,
    state: 'failed',
  });
  return `/admin/activity?${params}`;
}

export function usageHref(window: { since: string; until: string }): string {
  return `${USAGE_HREF}?${usageQuery({ since: window.since, until: window.until })}`;
}

/** "5 days left", or "Ended". */
export function leaseLeft(expiresAt: string, now: number): string {
  const left = Date.parse(expiresAt) - now;
  return left > 0 ? `${spanOf(left)} left` : 'Ended';
}

export function soonestLeases(servers: ServerSummary[], limit: number): ServerSummary[] {
  return servers
    .filter((server) => server.expiresAt !== null && Number.isFinite(Date.parse(server.expiresAt)))
    .sort((a, b) => Date.parse(a.expiresAt ?? '') - Date.parse(b.expiresAt ?? ''))
    .slice(0, limit);
}

/** The server list spells it two ways. */
export function isOnline(server: ServerSummary): boolean {
  return server.status.toLowerCase() === 'online';
}

/** The Audit log narrowed to the account an event affected, else the object it acted on. */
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
