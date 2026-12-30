import { describe, expect, it } from 'vitest';

import { inTimeZone } from '@/test/timeZone';

import actions from './actions.json';
import {
  actionInCategory,
  actionOptions,
  auditHref,
  auditFiltersFromQuery,
  auditQuery,
  canClear,
  clearedFilters,
  isFiltered,
  NO_FILTERS,
  queryFromAuditFilters,
  rowsQuery,
} from './filters';

describe('Audit log filters in the address bar', () => {
  it('reads every filter, and writes back only what differs from the default', () => {
    const query =
      'user=acct-7&target_type=sandbox&target_id=asbx_1&category=servers&actors=all' +
      '&q=lab&actor=juncheng&target=rtx&action=agent.runner_host.drain&from=2026-12-01&to=2026-12-02';
    const filters = auditFiltersFromQuery(query);

    expect(filters).toEqual({
      category: 'servers',
      everyone: true,
      q: 'lab',
      actor: 'juncheng',
      target: 'rtx',
      action: 'agent.runner_host.drain',
      period: 'dates',
      from: '2026-12-01',
      to: '2026-12-02',
      user: 'acct-7',
      object: { type: 'sandbox', id: 'asbx_1' },
      setting: null,
      entry: null,
    });
    expect(queryFromAuditFilters(filters)).toBe(query);
    expect(queryFromAuditFilters(NO_FILTERS)).toBe('');
  });

  it('reads a value the page does not offer as no filter', () => {
    expect(
      auditFiltersFromQuery(
        `category=nope&actors=some&from=yesterday&to=2026-13-45&target_type=host&q=${'x'.repeat(250)}`,
      ),
    ).toEqual({ ...NO_FILTERS, q: 'x'.repeat(200) });
  });

  it.each([
    ['of the deployment', 'document=application&setting=turns.max_running_per_user', {}],
    [
      'on one server',
      'document=server&setting=sandbox_memory_mib&host=runner-a',
      { host: 'runner-a' },
    ],
    [
      'of one lease',
      'document=lease&setting=renew_before_seconds&allocation_id=allocation-1',
      { allocation_id: 'allocation-1' },
    ],
  ])('holds the log to one setting %s', (_which, query, owner) => {
    const [document, key] = [...new URLSearchParams(query).values()];
    const filters = auditFiltersFromQuery(query);
    expect(filters.setting).toEqual({ document, key, ...owner });
    expect(queryFromAuditFilters(filters)).toBe(query);
    expect(isFiltered(filters)).toBe(true);
    expect(auditQuery(filters).setting).toEqual({ document, key, ...owner });
  });

  it('does not hold it to a setting that the address names in part', () => {
    for (const query of [
      'setting=turns.max_running_per_user',
      'document=application',
      'document=server&setting=sandbox_memory_mib',
      'document=server&setting=slots&allocation_id=allocation-1',
      'document=lease&setting=renew_before_seconds',
    ])
      expect(auditFiltersFromQuery(query)).toEqual(NO_FILTERS);
  });

  it('counts any narrowing as filtered, but not Automation', () => {
    expect(isFiltered(NO_FILTERS)).toBe(false);
    expect(isFiltered({ ...NO_FILTERS, everyone: true })).toBe(false);
    expect(isFiltered({ ...NO_FILTERS, to: '2026-12-01' })).toBe(true);
    expect(isFiltered({ ...NO_FILTERS, user: 'acct-7' })).toBe(true);
  });

  it('clears back to the history that a link opened, and has nothing to clear in that one', () => {
    const linked = {
      ...NO_FILTERS,
      object: { type: 'sandbox', id: 'sb-1' },
      everyone: true,
    };
    const narrowed = { ...linked, q: 'stop', category: 'sandboxes' as const, entry: 7 };
    expect(clearedFilters(narrowed)).toEqual(linked);
    expect(canClear(narrowed)).toBe(true);
    const setting = { document: 'server', key: 'sandbox_memory_mib', host: 'runner-a' };
    const ofSetting = { ...NO_FILTERS, setting, everyone: true };
    expect(clearedFilters({ ...ofSetting, actor: 'juncheng', period: '7d' })).toEqual(ofSetting);
    for (const held of [linked, { ...NO_FILTERS, user: 'acct-7' }, ofSetting, NO_FILTERS]) {
      expect(clearedFilters(held)).toEqual(held);
      expect(canClear(held)).toBe(false);
    }
    // The entry that is open hides no row.
    expect(canClear({ ...linked, entry: 7 })).toBe(false);
    expect(clearedFilters({ ...NO_FILTERS, user: 'acct-7', actor: 'juncheng' })).toEqual({
      ...NO_FILTERS,
      user: 'acct-7',
    });
    expect(clearedFilters({ ...NO_FILTERS, q: 'stop', everyone: true })).toEqual(NO_FILTERS);
  });

  it('keeps which entry is open apart from which rows there are', () => {
    const filters = auditFiltersFromQuery('q=lab&entry=9120');
    expect(filters.entry).toBe(9120);
    expect(queryFromAuditFilters(filters)).toBe('q=lab&entry=9120');
    expect(rowsQuery(filters)).toBe('q=lab');
    expect(isFiltered({ ...NO_FILTERS, entry: 9120 })).toBe(false);
    for (const entry of ['0', '-3', '1.5', 'last'])
      expect(auditFiltersFromQuery(`entry=${entry}`).entry).toBeNull();
  });

  it('takes days over a period, and leaves out Dates without a day', () => {
    expect(auditFiltersFromQuery('period=7d').period).toBe('7d');
    expect(auditFiltersFromQuery('period=7d&to=2026-12-02').period).toBe('dates');
    expect(auditFiltersFromQuery('period=1y').period).toBe('');
    expect(queryFromAuditFilters({ ...NO_FILTERS, period: '24h' })).toBe('period=24h');
    expect(queryFromAuditFilters({ ...NO_FILTERS, period: 'dates' })).toBe('');
  });

  it("links to one actor's actions, with automation shown when the actor is not a person", () => {
    expect(auditHref({ actor: 'admin:u-1', everyone: false })).toBe(
      '/admin/audit?actor=admin%3Au-1',
    );
    expect(auditHref({ actor: 'sandbox-deletion-worker', everyone: true })).toBe(
      '/admin/audit?actors=all&actor=sandbox-deletion-worker',
    );
  });
});

describe('what the server is asked for', () => {
  inTimeZone('Asia/Shanghai');

  it('asks for whole local days, from the first to the start of the day after the last', () => {
    expect(auditQuery({ ...NO_FILTERS, from: '2026-12-01', to: '2026-12-02' })).toMatchObject({
      since: '2026-11-30T16:00:00.000Z',
      until: '2026-12-02T16:00:00.000Z',
    });
    expect(auditQuery({ ...NO_FILTERS, from: '2026-12-02', to: '2026-12-01' })).toMatchObject({
      since: '2026-11-30T16:00:00.000Z',
      until: '2026-12-02T16:00:00.000Z',
    });
    expect(auditQuery({ ...NO_FILTERS, to: '2026-12-01' })).toMatchObject({
      since: null,
      until: '2026-12-01T16:00:00.000Z',
    });
  });

  it('counts a period back from the moment it asks', () => {
    const now = Date.parse('2026-12-29T12:00:00Z');
    expect(auditQuery({ ...NO_FILTERS, period: '24h' }, now)).toMatchObject({
      since: '2026-12-28T12:00:00.000Z',
      until: null,
    });
    expect(auditQuery({ ...NO_FILTERS, period: '7d' }, now)).toMatchObject({
      since: '2026-12-22T12:00:00.000Z',
      until: null,
    });
  });

  it('sends people unless asked for everyone, and leaves blank text out', () => {
    expect(auditQuery(NO_FILTERS)).toEqual({
      category: null,
      actors: 'people',
      user: null,
      target: null,
      setting: null,
      action: null,
      actor: null,
      targetText: null,
      q: null,
      since: null,
      until: null,
    });
    expect(
      auditQuery({ ...NO_FILTERS, everyone: true, target: 'rtx', object: { type: 'h', id: 'x' } }),
    ).toMatchObject({ actors: 'all', targetText: 'rtx', target: { type: 'h', id: 'x' } });
  });
});

describe('the Action menu', () => {
  it('offers every recorded action in words, grouped by kind of change', () => {
    const groups = actionOptions(null);
    expect(groups.map((group) => group.label)).toEqual([
      'Accounts',
      'Sign-up rules',
      'Settings',
      'Servers',
      'Sandboxes',
      'Admin access',
      'Measurements',
      'Data access',
    ]);
    expect(groups.flatMap((group) => group.options)).toHaveLength(actions.length);
    expect(groups.find((group) => group.label === 'Servers')?.options).toContainEqual({
      value: 'agent.runner_host.drain',
      label: 'Runner host drain',
    });
  });

  it("offers one kind's actions once it is chosen", () => {
    const [servers] = actionOptions('servers');
    expect(actionOptions('servers')).toHaveLength(1);
    expect(servers.options.every((option) => actionInCategory(option.value, 'servers'))).toBe(true);
    expect(actionInCategory('agent.runner_host.drain', 'accounts')).toBe(false);
    expect(actionInCategory('agent.runner_host.drain', null)).toBe(true);
  });
});
