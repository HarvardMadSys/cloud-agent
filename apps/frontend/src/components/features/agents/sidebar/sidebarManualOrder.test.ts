import { describe, expect, it } from 'vitest';

import { jobRow } from '@/test/agentJobs';
import {
  moveBeside,
  withGroupOrder,
  withNewProjects,
  withNewTasks,
  withViewOption,
} from './sidebarManualOrder';
import { DEFAULT_PREFERENCES, type SidebarPreferences } from './sidebarPreferences';
import { conversationRow, type SidebarConversation } from './useConversationList';

function row(
  id: string,
  {
    repo = 'owner/repo',
    pinnedAt = null as string | null,
    lastActivityAt = '2026-09-01T10:00:00Z',
    from = null as string | null,
  } = {},
) {
  return conversationRow({
    job: jobRow({
      id,
      thread_id: id,
      turn_no: 1,
      repo,
      task_prompt: id,
      state: 'succeeded',
      pinned_at: pinnedAt,
    }),
    title: id,
    archived: false,
    last_activity_at: lastActivityAt,
    forked_from_thread_id: from,
  });
}

const manual: SidebarPreferences = {
  ...DEFAULT_PREFERENCES,
  order: 'manual',
  manualInitialized: true,
};

describe('moveBeside', () => {
  it('moves a row just before its target', () => {
    expect(moveBeside(['a', 'b', 'c'], 'c', 'a', false)).toEqual(['c', 'a', 'b']);
  });

  it('moves a row just after its target', () => {
    expect(moveBeside(['a', 'b', 'c'], 'a', 'c', true)).toEqual(['b', 'c', 'a']);
    expect(moveBeside(['a', 'b', 'c'], 'a', 'b', true)).toEqual(['b', 'a', 'c']);
  });

  it('returns the peers unchanged for the same row or one that is not a peer', () => {
    const ids = ['a', 'b', 'c'];
    expect(moveBeside(ids, 'b', 'b', true)).toBe(ids);
    expect(moveBeside(ids, 'x', 'b', true)).toBe(ids);
    expect(moveBeside(ids, 'a', 'x', true)).toBe(ids);
    expect(moveBeside(ids, 'x', 'b', false)).toBe(ids);
  });
});

describe('withGroupOrder', () => {
  it('replaces the project order', () => {
    const old = { ...manual, projects: ['a/one', 'a/two'] };
    expect(withGroupOrder(old, 'projects', ['a/one', 'a/two'], ['a/two', 'a/one'])).toEqual({
      ...old,
      projects: ['a/two', 'a/one'],
    });
  });

  it('keeps rows that are not peers in their places and fills the peers in their new order', () => {
    const old = { ...manual, tasks: { flat: ['a', 'x', 'b', 'y', 'c'], pinned: ['p'] } };
    expect(withGroupOrder(old, 'flat', ['a', 'b', 'c'], ['c', 'a', 'b']).tasks).toEqual({
      flat: ['c', 'x', 'a', 'y', 'b'],
      pinned: ['p'],
    });
  });

  it('starts from the peers when nothing is saved, and adds peers the saved list lacks at the end', () => {
    expect(withGroupOrder(manual, 'flat', ['a', 'b'], ['b', 'a']).tasks).toEqual({
      flat: ['b', 'a'],
    });
    const old = { ...manual, tasks: { flat: ['a', 'x', 'b'] } };
    expect(withGroupOrder(old, 'flat', ['a', 'b', 'c'], ['c', 'a', 'b']).tasks.flat).toEqual([
      'c',
      'x',
      'a',
      'b',
    ]);
  });
});

describe('withNewTasks', () => {
  it('changes nothing before the order was ever manual', () => {
    expect(withNewTasks(DEFAULT_PREFERENCES, [row('a')])).toBe(DEFAULT_PREFERENCES);
  });

  it('adds an unpinned row to the flat list and its project, and a pinned row to the pins', () => {
    const old = { ...manual, tasks: { flat: ['x'] } };
    expect(
      withNewTasks(old, [
        row('a', { repo: 'owner/one' }),
        row('p', { pinnedAt: '2026-09-02T10:00:00Z' }),
      ]).tasks,
    ).toEqual({ flat: ['x', 'a'], 'repo:owner/one': ['a'], pinned: ['p'] });
  });

  it('keeps adding after the order went back to updated', () => {
    const old = { ...manual, order: 'updated' as const };
    expect(withNewTasks(old, [row('a')]).tasks).toEqual({ flat: ['a'], 'repo:owner/repo': ['a'] });
  });

  it('returns the same preferences when every row is known', () => {
    const old = { ...manual, tasks: { flat: ['a'], 'repo:owner/repo': ['a'] } };
    expect(withNewTasks(old, [row('a')])).toBe(old);
  });
});

describe('withNewProjects', () => {
  it('changes nothing before the order was ever manual', () => {
    expect(withNewProjects(DEFAULT_PREFERENCES, [{ repo: 'a/one' }])).toBe(DEFAULT_PREFERENCES);
  });

  it('adds new projects at the end and returns the same preferences when none are new', () => {
    const old = { ...manual, projects: ['a/two'] };
    expect(withNewProjects(old, [{ repo: 'a/one' }, { repo: 'a/two' }]).projects).toEqual([
      'a/two',
      'a/one',
    ]);
    expect(withNewProjects(old, [{ repo: 'a/two' }])).toBe(old);
  });
});

describe('withViewOption', () => {
  const known = new Map<string, SidebarConversation>(
    [
      row('old', { repo: 'owner/one', lastActivityAt: '2026-09-01T10:00:00Z' }),
      row('new', { repo: 'owner/two', lastActivityAt: '2026-09-03T10:00:00Z' }),
      row('pin', { pinnedAt: '2026-09-02T10:00:00Z' }),
      row('also', { repo: 'owner/one', lastActivityAt: '2026-09-02T10:00:00Z' }),
    ].map((item) => [item.key, item]),
  );
  const folders = [{ repo: 'owner/two' }, { repo: 'owner/one' }];

  it('sets the grouping, and the updated order, as chosen', () => {
    expect(withViewOption(DEFAULT_PREFERENCES, 'group', 'flat', known, folders)).toEqual({
      ...DEFAULT_PREFERENCES,
      group: 'flat',
      groupChosen: true,
    });
    expect(withViewOption(manual, 'order', 'updated', known, folders)).toEqual({
      ...manual,
      order: 'updated',
    });
  });

  it('starts the first manual order from the order shown', () => {
    expect(withViewOption(DEFAULT_PREFERENCES, 'order', 'manual', known, folders)).toEqual({
      ...DEFAULT_PREFERENCES,
      order: 'manual',
      manualInitialized: true,
      projects: ['owner/two', 'owner/one'],
      tasks: {
        flat: ['new', 'also', 'old'],
        pinned: ['pin'],
        'repo:owner/two': ['new'],
        'repo:owner/one': ['also', 'old'],
      },
    });
  });

  it('keeps a family where the list showed it when the first manual order starts', () => {
    const rows = [
      row('task', { lastActivityAt: '2026-09-01T10:00:00Z' }),
      row('other', { lastActivityAt: '2026-09-02T10:00:00Z' }),
      row('fork', { lastActivityAt: '2026-09-03T10:00:00Z', from: 'task' }),
    ];
    const known = new Map(rows.map((item) => [item.key, item]));
    const { tasks } = withViewOption(DEFAULT_PREFERENCES, 'order', 'manual', known, []);
    expect(tasks.flat).toEqual(['task', 'fork', 'other']);
    expect(tasks['repo:owner/repo']).toEqual(['task', 'fork', 'other']);
  });

  it('keeps the saved manual order when manual order is chosen again', () => {
    const old = {
      ...manual,
      order: 'updated' as const,
      projects: ['a/one'],
      tasks: { flat: ['x'] },
    };
    expect(withViewOption(old, 'order', 'manual', known, folders)).toEqual({
      ...old,
      order: 'manual',
    });
  });
});
