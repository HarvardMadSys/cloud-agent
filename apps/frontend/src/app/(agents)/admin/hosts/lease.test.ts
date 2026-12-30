import { describe, expect, it } from 'vitest';

import type { ComputeAllocation, ComputeOperation } from '@/lib/api/compute';
import { allocation, OVERVIEW_NOW as NOW, serverOperation } from '@/test/adminOverview';
import { renewalPolicy } from '@/test/compute';

import { lastAsked, leaseNeedsAttention, leaseOutlook } from './lease';

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
const iso = (time: number) => new Date(time).toISOString();

const ENDS = NOW + 2 * DAY;
const elm = (over: Partial<ComputeAllocation> = {}) =>
  allocation('elm', { expires_at: iso(ENDS), ...over });
const automatic = {
  management_mode: 'manage',
  policy: renewalPolicy({ enabled: true }),
} as const;
const renewal = (over: Partial<ComputeOperation> = {}) =>
  serverOperation('elm', 'extend', {
    state: 'failed',
    request_id: `renew:elm:${ENDS / 1000}:3`,
    ...over,
  });

describe('what becomes of a lease', () => {
  const outlook = (over: Partial<ComputeAllocation>, ...asked: ComputeOperation[]) =>
    leaseOutlook(elm(over), asked, NOW);

  it('is said from its settings and its last renewal', () => {
    expect(outlook({})).toBe('ends');
    expect(outlook(automatic)).toBe('renews');
    expect(outlook({ ...automatic, management_mode: 'observe' })).toBe('ends');
    const replaced = { enabled: true, decide_at: null, replace_after: null, last: null };
    expect(outlook({ management_mode: 'manage', rotation: replaced })).toBe('renews');
    expect(outlook(automatic, renewal())).toBe('refused');
    expect(outlook({ ...automatic, desired_state: 'absent' }, renewal())).toBe('released');
    expect(outlook({ ...automatic, expires_at: iso(NOW - MINUTE) })).toBe('unclear');
  });

  it('says why nothing is asked for a lease that is to renew itself', () => {
    const refusedAccount = {
      blocked_reasons: [{ code: 'credential_rejected', message: 'Save a working one.' }],
    };
    expect(outlook({ ...automatic, ...refusedAccount })).toBe('accountRefused');
    expect(outlook({ ...automatic, expiration_known: false })).toBe('endUnknown');
    expect(outlook({ ...automatic, expires_at: null })).toBe('endUnknown');
    expect(outlook({ ...refusedAccount, expiration_known: false })).toBe('ends');
    const stale = { blocked_reasons: [{ code: 'observation_stale', message: 'Not answering.' }] };
    expect(outlook({ ...automatic, ...stale })).toBe('renews');
    // The request that was refused says more.
    expect(outlook({ ...automatic, ...refusedAccount }, renewal())).toBe('refused');
  });

  it('says first that its account needs its token, where the lease is to renew itself', () => {
    const needsToken = {
      blocked_reasons: [{ code: 'credential_address_changed', message: 'Enter it again.' }],
    };
    expect(outlook({ ...automatic, ...needsToken })).toBe('accountNeedsToken');
    expect(outlook({ ...automatic, ...needsToken, expiration_known: false })).toBe(
      'accountNeedsToken',
    );
    // Asking again would be refused as well until then.
    expect(outlook({ ...automatic, ...needsToken }, renewal())).toBe('accountNeedsToken');
    expect(outlook(needsToken)).toBe('ends');
    expect(outlook({ ...automatic, ...needsToken, desired_state: 'absent' })).toBe('released');
  });

  it('is unclear while its last renewal is in doubt', () => {
    const last = (over: Partial<ComputeOperation>) => outlook(automatic, renewal(over));
    expect(last({ state: 'unknown' })).toBe('unclear');
    expect(last({ state: 'running', updated_at: iso(NOW - 2 * DAY) })).toBe('unclear');
    expect(last({ state: 'running', updated_at: iso(NOW - MINUTE) })).toBe('renews');
    expect(last({ state: 'succeeded' })).toBe('renews');
  });

  it('is not called a renewal while nobody has read whether one was refused', () => {
    expect(leaseOutlook(elm(automatic), null, NOW)).toBeNull();
    expect(leaseOutlook(elm(), null, NOW)).toBe('ends');
    expect(leaseOutlook(elm({ desired_state: 'absent' }), null, NOW)).toBe('released');
  });

  it('is not refused because of a request by hand that an update or a replacement followed', () => {
    const asked = renewal({ request_id: 'by-hand', created_at: iso(NOW - 9 * DAY) });
    const later = (over: Partial<ComputeOperation> = {}) =>
      serverOperation('elm', 'upgrade', { created_at: iso(NOW - 8 * DAY), ...over });
    expect(outlook({}, asked)).toBe('refused');
    expect(outlook({}, later(), asked)).toBe('ends');
    expect(outlook(automatic, later({ kind: 'rotate' }), asked)).toBe('renews');
    for (const other of [
      later({ state: 'failed' }),
      later({ kind: 'inspect' }),
      later({ allocation_id: 'oak' }),
      later({ created_at: iso(NOW - 10 * DAY) }),
    ])
      expect(outlook({}, other, asked)).toBe('refused');
    // An automatic one was asked for this very end, which an update has not moved.
    expect(outlook(automatic, later(), renewal({ created_at: iso(NOW - 9 * DAY) }))).toBe(
      'refused',
    );
  });

  it('is called out where it was refused, or ends soon with nothing to renew it', () => {
    expect(leaseNeedsAttention('ends', 3 * DAY)).toBe(true);
    expect(leaseNeedsAttention('ends', 4 * DAY)).toBe(false);
    expect(leaseNeedsAttention('refused', 9 * DAY)).toBe(true);
    expect(leaseNeedsAttention('accountNeedsToken', 40 * DAY)).toBe(true);
    for (const outlook of ['accountRefused', 'endUnknown'] as const) {
      expect(leaseNeedsAttention(outlook, 3 * DAY)).toBe(true);
      expect(leaseNeedsAttention(outlook, 4 * DAY)).toBe(false);
    }
    expect(leaseNeedsAttention('renews', HOUR)).toBe(false);
    expect(leaseNeedsAttention(null, HOUR)).toBe(false);
  });
});

it('finds the newest request for the lease, also one that moved its end', () => {
  const newest = renewal({ id: 'newest', state: 'succeeded', request_id: 'renew:elm:1:1' });
  const operations = [
    serverOperation('oak', 'extend'),
    serverOperation('elm', 'inspect'),
    newest,
    renewal({ id: 'older' }),
  ];
  expect(lastAsked(elm(), operations)).toBe(newest);
  expect(lastAsked(elm(), [])).toBeNull();
});
