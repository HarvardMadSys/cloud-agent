import { describe, expect, it } from 'vitest';

import type { AdminAuditLogEntry } from '@/lib/api/admin';

import { selectionFromQuery } from '../activity/filters';
import type { ServerSummary } from '../hosts/serverStatus';
import {
  auditEventHref,
  dayTime,
  dayTurnsHref,
  failedTurnsHref,
  leaseLeft,
  leaseWeeks,
  RUNNING_HREF,
  soonestLeases,
  spanOf,
  spanSince,
  usageHref,
} from './present';

const NOW = Date.UTC(2026, 11, 21, 12);
const HOUR = 3_600_000;
const DAY = 24 * HOUR;
const iso = (time: number) => new Date(time).toISOString();

describe('a span of time', () => {
  const MINUTE = 60_000;
  const DAY = 24 * HOUR;

  it('is in the largest whole unit, and in days from two of them', () => {
    expect(spanOf(10 * DAY + 5 * HOUR)).toBe('10 days');
    expect(spanOf(2 * DAY)).toBe('2 days');
    expect(spanOf(2 * DAY - MINUTE)).toBe('47 hours');
    expect(spanOf(HOUR)).toBe('1 hour');
    expect(spanOf(42 * MINUTE)).toBe('42 minutes');
    expect(spanOf(MINUTE)).toBe('1 minute');
    expect(spanOf(59_000)).toBe('less than a minute');
  });

  it('is never negative, and null when the time cannot be read', () => {
    expect(spanSince(iso(NOW + HOUR), NOW)).toBe('less than a minute');
    expect(spanSince('not a time', NOW)).toBeNull();
    expect(spanSince(null, NOW)).toBeNull();
  });

  it('says what is left of a lease, or that it has ended', () => {
    expect(leaseLeft(iso(NOW + 5 * DAY), NOW)).toBe('5 days left');
    expect(leaseLeft(iso(NOW), NOW)).toBe('Ended');
  });
});

describe('when something was', () => {
  // In the viewer's own time, whichever it is here.
  const at = (day: number, hour: number, year = 2026) => new Date(year, 11, day, hour, 5).getTime();

  it('names the day unless it is today, and the year unless it is this one', () => {
    const now = at(21, 12);
    expect(dayTime(at(21, 9), now)).toBe('09:05');
    expect(dayTime(at(21, 0), now)).toBe('00:05');
    expect(dayTime(at(20, 23), now)).toBe('Yesterday, 23:05');
    expect(dayTime(at(19, 18), now)).toBe('Dec 19, 18:05');
    expect(dayTime(at(19, 18, 2025), now)).toBe('Dec 19, 2025, 18:05');
  });
});

describe('where the lines lead', () => {
  const activity = (href: string) => {
    const url = new URL(href, 'https://agent.example');
    expect(url.pathname).toBe('/admin/activity');
    return selectionFromQuery(url.search, new Date(NOW));
  };

  it('opens the turns that run now, however long ago each was sent', () => {
    const { level, days, filters, error } = activity(RUNNING_HREF);
    expect({ level, days, state: filters.state, error }).toEqual({
      level: 'turns',
      days: 90,
      state: 'running',
      error: null,
    });
  });

  it('opens the turns of the day that a bar counts', () => {
    const day = { since: iso(NOW - 12 * HOUR), until: iso(NOW) };
    const { level, filters, error } = activity(dayTurnsHref(day));
    expect({ level, error }).toEqual({ level: 'turns', error: null });
    expect(filters).toMatchObject(day);
  });

  it('opens the failed turns of exactly the counted window in Activity', () => {
    const href = failedTurnsHref({ since: iso(NOW - 24 * HOUR), until: iso(NOW) });
    const url = new URL(href, 'https://agent.example');
    expect(url.pathname).toBe('/admin/activity');
    expect([...url.searchParams.keys()]).toEqual(['level', 'since', 'until', 'state']);
    expect(url.searchParams.get('state')).toBe('failed');
    expect(url.searchParams.get('level')).toBe('turns');
  });

  it('opens Usage for exactly the ranked window', () => {
    expect(usageHref({ since: iso(NOW - 7 * 24 * HOUR), until: iso(NOW) })).toBe(
      `/admin/usage?since=${encodeURIComponent(iso(NOW - 7 * 24 * HOUR))}&until=${encodeURIComponent(iso(NOW))}`,
    );
    expect(usageHref(null)).toBe('/admin/usage');
  });

  it("opens an event's account, else its object, else the whole audit log", () => {
    const entry = {
      target_user_id: 'acct-1',
      target_type: 'account',
      target_id: 'acct-1',
    } as AdminAuditLogEntry;
    expect(auditEventHref(entry)).toBe('/admin/audit?user=acct-1');
    expect(
      auditEventHref({ ...entry, target_user_id: null, target_type: 'host', target_id: 'gpu box' }),
    ).toBe('/admin/audit?target_type=host&target_id=gpu+box');
    expect(
      auditEventHref({
        ...entry,
        target_user_id: null,
        target_type: 'setting',
        target_id: 'application',
      }),
    ).toBe('/admin/audit?target_type=setting&target_id=application');
    expect(auditEventHref({ ...entry, target_user_id: null })).toBe('/admin/audit');
    expect(auditEventHref({ ...entry, target_user_id: null, target_type: 'unknown' })).toBe(
      '/admin/audit',
    );
  });
});

describe('the leases that end first', () => {
  const server = (name: string, expiresAt: string | null): ServerSummary => ({
    key: name,
    name,
    status: 'Online',
    expiresAt,
    words: name,
  });

  it('lists only servers with a lease, soonest first, up to the limit', () => {
    const servers = [
      server('late', iso(NOW + 147 * HOUR)),
      server('none', null),
      server('soon', iso(NOW + 2 * HOUR)),
      server('middle', iso(NOW + 20 * HOUR)),
      server('unreadable', 'later'),
    ];
    expect(soonestLeases(servers, 2).map((item) => item.name)).toEqual(['soon', 'middle']);
    expect(soonestLeases(servers, 5).map((item) => item.name)).toEqual(['soon', 'middle', 'late']);
  });

  it('draws them on an axis of two to four weeks that holds the longest', () => {
    const weeks = (...days: number[]) =>
      leaseWeeks(
        days.map((left) => ({ expiresAt: iso(NOW + left * DAY) })),
        NOW,
      );
    expect(weeks(-1)).toBe(2);
    expect(weeks(3, 14)).toBe(2);
    expect(weeks(3, 14.5)).toBe(3);
    expect(weeks(200)).toBe(4);
  });
});
