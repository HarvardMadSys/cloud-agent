import { describe, expect, it } from 'vitest';

import { inTimeZone } from '@/test/timeZone';

import actions from './actions.json';
import {
  actionInCategory,
  actionOptions,
  actorHistory,
  auditFiltersFromQuery,
  auditQuery,
  clearForm,
  isFiltered,
  NO_FILTERS,
  queryFromAuditFilters,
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
      from: '2026-12-01',
      to: '2026-12-02',
      user: 'acct-7',
      object: { type: 'sandbox', id: 'asbx_1' },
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

  it('counts any narrowing as filtered, but not Include automation', () => {
    expect(isFiltered(NO_FILTERS)).toBe(false);
    expect(isFiltered({ ...NO_FILTERS, everyone: true })).toBe(false);
    expect(isFiltered({ ...NO_FILTERS, to: '2026-12-01' })).toBe(true);
    expect(isFiltered({ ...NO_FILTERS, user: 'acct-7' })).toBe(true);
  });

  it('clears the form and the kind, but not a history or Include automation', () => {
    const history = { user: 'acct-7', object: { type: 'sandbox', id: 'asbx_1' }, everyone: true };
    expect(clearForm({ ...NO_FILTERS, ...history, category: 'sandboxes', q: 'rtx' })).toEqual({
      ...NO_FILTERS,
      ...history,
    });
    // Nothing to clear: Show everything, not Clear filters, leaves a history.
    expect(clearForm({ ...NO_FILTERS, ...history })).toBeNull();
    expect(clearForm({ ...NO_FILTERS, everyone: true })).toBeNull();
    expect(clearForm({ ...NO_FILTERS, from: '2026-12-01' })).toEqual(NO_FILTERS);
  });

  it("links to one actor's actions, with automation shown when the actor is not a person", () => {
    expect(actorHistory('admin:u-1', true)).toBe('/admin/audit?actor=admin%3Au-1');
    expect(actorHistory('sandbox-deletion-worker', false)).toBe(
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
    // A range given backwards is read forwards.
    expect(auditQuery({ ...NO_FILTERS, from: '2026-12-02', to: '2026-12-01' })).toMatchObject({
      since: '2026-11-30T16:00:00.000Z',
      until: '2026-12-02T16:00:00.000Z',
    });
    expect(auditQuery({ ...NO_FILTERS, to: '2026-12-01' })).toMatchObject({
      since: null,
      until: '2026-12-01T16:00:00.000Z',
    });
  });

  it('sends people unless asked for everyone, and leaves blank text out', () => {
    expect(auditQuery(NO_FILTERS)).toEqual({
      category: null,
      actors: 'people',
      user: null,
      target: null,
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
