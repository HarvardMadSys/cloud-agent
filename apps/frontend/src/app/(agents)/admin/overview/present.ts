// Where the Overview's lines, figures and rows lead, and how they say a span of time. Each link
// opens the page narrowed to what its line counted, so the number and the rows there agree. Not in
// `page.tsx`, because Next type-checks a page's exports.

import type { AdminAuditLogEntry } from '@/lib/api/admin';
import type { AdminUsageFilters } from '@/lib/api/adminUsage';

import type { ServerSummary } from '../hosts/serverStatus';
import { countOf } from '../shared';
import { usageQuery } from '../usage/present';

const MINUTE_MS = 60_000;
export const HOUR_MS = 60 * MINUTE_MS;
export const DAY_MS = 24 * HOUR_MS;

export const PENDING_HREF = '/admin/users?status=pending';
export const AUDIT_HREF = '/admin/audit';
export const USAGE_HREF = '/admin/usage';
export const SANDBOXES_HREF = '/admin/sandboxes';

const ACTIVITY_HREF = '/admin/activity';

/** Activity asks for a window with every filter, and no turn runs for as long as its longest. */
export const RUNNING_HREF = `${ACTIVITY_HREF}?level=turns&days=90&state=running`;

export const sandboxHref = (id: string) => `${SANDBOXES_HREF}/${encodeURIComponent(id)}`;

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

/** How long ago something was; null when the time cannot be read. */
export function spanSince(since: string | null | undefined, now: number): string | null {
  const span = now - Date.parse(since ?? '');
  return Number.isFinite(span) ? spanOf(span) : null;
}

const CLOCK: Intl.DateTimeFormatOptions = { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' };

/** `09:12` for today, `Yesterday, 09:12`, or `Dec 27, 09:12`, in the viewer's time. */
export function dayTime(time: number, now: number = Date.now()): string {
  const at = new Date(time);
  const clock = at.toLocaleTimeString('en-US', CLOCK);
  const today = new Date(now);
  if (at.toDateString() === today.toDateString()) return clock;
  today.setDate(today.getDate() - 1);
  if (at.toDateString() === today.toDateString()) return `Yesterday, ${clock}`;
  const day = at.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    ...(at.getFullYear() === new Date(now).getFullYear() ? {} : { year: 'numeric' }),
  });
  return `${day}, ${clock}`;
}

interface Window {
  since: string;
  until: string;
}

/** Turns, since Activity opens at sessions, which are fewer. */
function turnsHref({ since, until }: Window, filters: { state?: string } = {}): string {
  const params = new URLSearchParams({ level: 'turns', since, until, ...filters });
  return `${ACTIVITY_HREF}?${params}`;
}

export const failedTurnsHref = (window: Window) => turnsHref(window, { state: 'failed' });

/** The turns that a day's bar counts. */
export const dayTurnsHref = (day: Window) => turnsHref(day);

/** Usage for exactly the week that was counted, or as it opens while that is not known. */
export function usageHref(filters: AdminUsageFilters | null): string {
  return filters ? `${USAGE_HREF}?${usageQuery(filters)}` : USAGE_HREF;
}

/** "5 days left", or "Ended". */
export function leaseLeft(expiresAt: string, now: number): string {
  const left = Date.parse(expiresAt) - now;
  return left > 0 ? `${spanOf(left)} left` : 'Ended';
}

/** The servers whose leases end first. */
export function soonestLeases<T extends ServerSummary>(
  servers: T[],
  limit: number,
): (T & { expiresAt: string })[] {
  return servers
    .filter(
      (server): server is T & { expiresAt: string } =>
        server.expiresAt !== null && Number.isFinite(Date.parse(server.expiresAt)),
    )
    .sort((a, b) => Date.parse(a.expiresAt) - Date.parse(b.expiresAt))
    .slice(0, limit);
}

/** How many weeks the leases' axis covers: the fewest from two to four that hold them all. */
export function leaseWeeks(leases: { expiresAt: string }[], now: number): number {
  const longest = Math.max(0, ...leases.map(({ expiresAt }) => Date.parse(expiresAt) - now));
  return Math.min(4, Math.max(2, Math.ceil(longest / (7 * DAY_MS))));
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
