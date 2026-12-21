import { describe, expect, it } from 'vitest';

import type { AdminAuditLogEntry } from '@/lib/api/admin';

import type { ServerSummary } from '../hosts/serverStatus';
import { auditEventHref, failedTurnsHref, soonestLeases, usageHref, waitedFor } from './present';

const NOW = Date.UTC(2026, 11, 21, 12);
const HOUR = 3_600_000;
const iso = (time: number) => new Date(time).toISOString();

describe('how long an application has waited', () => {
  it('says the largest whole unit', () => {
    expect(waitedFor(iso(NOW - 10 * 24 * HOUR - 5 * HOUR), NOW)).toBe('10 days');
    expect(waitedFor(iso(NOW - 24 * HOUR), NOW)).toBe('1 day');
    expect(waitedFor(iso(NOW - 23 * HOUR), NOW)).toBe('23 hours');
    expect(waitedFor(iso(NOW - HOUR), NOW)).toBe('1 hour');
    expect(waitedFor(iso(NOW - 59 * 60_000), NOW)).toBe('less than an hour');
  });

  it('never says a negative time, and says so when the time cannot be read', () => {
    expect(waitedFor(iso(NOW + HOUR), NOW)).toBe('less than an hour');
    expect(waitedFor('not a time', NOW)).toBe('an unknown time');
  });
});

describe('where the cards lead', () => {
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
});
