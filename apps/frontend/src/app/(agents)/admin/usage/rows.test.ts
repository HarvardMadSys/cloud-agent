import { describe, expect, it } from 'vitest';

import type {
  AdminUsageAggregate,
  AdminUsageBreakdown,
  AdminUsageProvidedCost,
} from '@/lib/api/adminUsage';
import { accountAdminEn } from '@/lib/i18n/dictionaries/accountAdmin';

import { adminUserHref } from '../adminLinks';
import { accountStatus, rankedCosts, rankingCsv, rankingFileName, rankingRows } from './rows';

function aggregate(runs: number, tokensIn: number | null, tokensOut = 10): AdminUsageAggregate {
  const totals = {
    tokens_in: tokensIn,
    tokens_out: tokensOut,
    cache_read: null,
    cache_write: null,
    reasoning: null,
  };
  return {
    run_count: runs,
    totals: tokensIn === null ? null : totals,
    unknown_rows: null,
    status_counts: { available: runs, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
  };
}

const users: AdminUsageBreakdown = {
  group_count: 24,
  groups: [
    { key: 'owner-one', usage: aggregate(3, 600_000, 9_000) },
    { key: '=HYPERLINK("x")', usage: aggregate(1, null) },
  ],
  other: { key: null, usage: aggregate(2, 381_000, 10_000) },
};
const whole = aggregate(6, 981_000, 19_000);

describe('rankingRows', () => {
  it('lists each ranked group, then the rest as Other', () => {
    const rows = rankingRows(users, 'user');
    expect(rows.map((row) => [row.key, row.name, row.rest])).toEqual([
      ['owner-one', 'owner-one', false],
      ['=HYPERLINK("x")', '=HYPERLINK("x")', false],
      [null, 'Other · 22 users', true],
    ]);
  });

  it('names an unknown model, and has no Other when every group is ranked', () => {
    const rows = rankingRows(
      { group_count: 1, groups: [{ key: null, usage: aggregate(1, 5) }], other: null },
      'model',
    );
    expect(rows.map((row) => [row.key, row.name, row.rest])).toEqual([
      [null, 'Unknown model', false],
    ]);
  });
});

describe('accountStatus', () => {
  it('says why an account cannot run agents now', () => {
    expect(accountStatus({ status: 'suspended', admission: 'revoked' })).toEqual({
      label: 'Suspended',
      tone: 'warning',
    });
    expect(accountStatus({ status: 'deleted', admission: 'revoked' })?.label).toBe('Closed');
    expect(accountStatus({ status: 'active', admission: 'revoked' })).toEqual({
      label: 'Access withdrawn',
      tone: 'error',
    });
    expect(accountStatus({ status: 'active', admission: 'pending' })?.label).toBe(
      'Waiting for approval',
    );
    expect(accountStatus({ status: 'active', admission: 'rejected' })?.label).toBe('Declined');
  });

  it('uses the words of the account’s own page', () => {
    for (const admission of ['pending', 'rejected', 'revoked'] as const)
      expect(accountStatus({ status: 'active', admission })?.label).toBe(
        accountAdminEn[`adminAccounts.access.${admission}`],
      );
    expect(accountStatus({ status: 'suspended', admission: 'revoked' })?.label).toBe(
      accountAdminEn['adminAccounts.state.suspended'],
    );
  });

  it('marks nothing for an account that can run agents, or an owner with no account', () => {
    expect(accountStatus({ status: 'active', admission: 'approved' })).toBeNull();
    expect(accountStatus({ status: 'active', admission: 'not_applied' })).toBeNull();
    expect(accountStatus(undefined)).toBeNull();
  });
});

describe('rankingCsv', () => {
  const cost: AdminUsageProvidedCost = {
    first_day: '2026-09-03',
    last_day: '2026-09-10',
    cost_microusd: 3_250_000,
    requests: 4,
    estimated_requests: 0,
    unpriced_requests: 0,
    by_user: { 'owner-one': 1_250_000 },
    by_model: { 'model-a': 2_000_000 },
    by_day: [],
    previous: {
      first_day: '2026-08-26',
      last_day: '2026-09-02',
      cost_microusd: 0,
      requests: 0,
      unpriced_requests: 0,
    },
  };

  it('has a header row and the numbers each row shows, Other included', () => {
    const csv = rankingCsv({
      noun: 'user',
      rows: rankingRows(users, 'user'),
      whole,
      accounts: { 'owner-one': { status: 'suspended', admission: 'revoked' } },
    });
    expect(csv.split('\r\n')).toEqual([
      // The mark a spreadsheet needs to read non-English names as UTF-8.
      '\uFEFFUser,Account status,Turns,Tokens,Input tokens,Output tokens,Share of selection (%)',
      'owner-one,Suspended,3,609000,600000,9000,61',
      // A name a spreadsheet would run as a formula is kept as text.
      '"\'=HYPERLINK(""x"")",,1,,,,0',
      'Other · 22 users,,2,391000,381000,10000,39',
      '',
    ]);
  });

  it('says Active for an account in good standing and adds the estimated cost', () => {
    const csv = rankingCsv({
      noun: 'user',
      rows: rankingRows({ ...users, other: null, group_count: 2 }, 'user'),
      whole,
      accounts: { 'owner-one': { status: 'active', admission: 'approved' } },
      costs: rankedCosts(cost, 'user'),
    });
    const [header, first, second] = csv.split('\r\n');
    // The other columns count the window; the cost, every UTC day it touches.
    expect(header).toBe(
      '\uFEFFUser,Account status,Turns,Tokens,Input tokens,Output tokens,Share of selection (%),' +
        'Estimated cost of provided models (USD) over the whole UTC days 2026-09-03 to 2026-09-10',
    );
    expect(first).toBe('owner-one,Active,3,609000,600000,9000,61,1.250000');
    // No recorded cost is no value, as the list shows a dash.
    expect(second.endsWith(',0,')).toBe(true);
  });

  it('names a single UTC day as one day, and costs a model by the models it records', () => {
    const csv = rankingCsv({
      noun: 'model',
      rows: rankingRows(
        { group_count: 1, groups: [{ key: 'model-a', usage: whole }], other: null },
        'model',
      ),
      whole,
      costs: rankedCosts({ ...cost, last_day: cost.first_day }, 'model'),
    });
    expect(csv).toBe(
      '\uFEFFModel,Turns,Tokens,Input tokens,Output tokens,Share of selection (%),' +
        'Estimated cost of provided models (USD) over the whole UTC day 2026-09-03\r\n' +
        'model-a,6,1000000,981000,19000,100,2.000000\r\n',
    );
  });

  it('lists models without an account status', () => {
    const csv = rankingCsv({
      noun: 'model',
      rows: rankingRows(
        { group_count: 1, groups: [{ key: 'model-a', usage: whole }], other: null },
        'model',
      ),
      whole,
      costs: null,
    });
    expect(csv).toBe(
      '\uFEFFModel,Turns,Tokens,Input tokens,Output tokens,Share of selection (%)\r\n' +
        'model-a,6,1000000,981000,19000,100\r\n',
    );
  });
});

describe('rankingFileName', () => {
  it("names the ranking and its window's UTC days", () => {
    expect(
      rankingFileName('user', {
        since: '2026-09-03T00:00:00.000Z',
        until: '2026-09-10T02:00:00+05:00',
      }),
    ).toBe('usage-users-2026-09-03-to-2026-09-09.csv');
    expect(rankingFileName('model', {})).toBe('usage-models-window-to-window.csv');
  });
});

describe('adminUserHref', () => {
  it('opens the account’s own page in People', () => {
    expect(adminUserHref('01JF8Z6Q3V0R5K7N2M4P6T8W9Y')).toBe(
      '/admin/users/01JF8Z6Q3V0R5K7N2M4P6T8W9Y',
    );
    expect(adminUserHref('a b&c')).toBe('/admin/users/a%20b%26c');
  });
});
