import { describe, expect, it } from 'vitest';

import { jobRow } from '@/test/agentJobs';
import { flatListRows, pinnedListRows, visibleRows } from './sidebarListRows';
import type { SidebarPinUpdate } from './SidebarRows';
import { conversationRow } from './useConversationList';

function row(
  id: string,
  {
    pinnedAt = null as string | null,
    lastActivityAt = '2026-09-01T10:00:00Z',
    archived = false,
  } = {},
) {
  return conversationRow({
    job: jobRow({
      id,
      thread_id: id,
      turn_no: 1,
      repo: 'owner/repo',
      task_prompt: id,
      state: 'succeeded',
      pinned_at: pinnedAt,
    }),
    title: id,
    archived,
    last_activity_at: lastActivityAt,
  });
}

const keys = (rows: { key: string }[]) => rows.map((item) => item.key);
const noUpdates = new Map<string, SidebarPinUpdate>();
const noneHidden = new Set<string>();

describe('visibleRows', () => {
  it('drops hidden rows unless they are archived', () => {
    const rows = [row('shown'), row('hidden'), row('archived', { archived: true })];
    expect(keys(visibleRows(rows, new Set(['hidden', 'archived'])))).toEqual(['shown', 'archived']);
  });
});

describe('flatListRows', () => {
  it('lists unpinned, unarchived, unhidden rows by activity', () => {
    const list = {
      rows: [
        row('old', { lastActivityAt: '2026-09-01T10:00:00Z' }),
        row('pinned', { pinnedAt: '2026-09-02T10:00:00Z' }),
        row('archived', { archived: true }),
        row('hidden'),
        row('new', { lastActivityAt: '2026-09-03T10:00:00Z' }),
      ],
      loadedRefresh: 1,
    };
    expect(keys(flatListRows(list, noUpdates, undefined, new Set(['hidden'])))).toEqual([
      'new',
      'old',
    ]);
  });

  it('adds the open conversation once, unless it is archived', () => {
    const list = { rows: [row('loaded')], loadedRefresh: 1 };
    const open = row('open', { lastActivityAt: '2026-09-03T10:00:00Z' });
    expect(keys(flatListRows(list, noUpdates, open, noneHidden))).toEqual(['open', 'loaded']);
    expect(keys(flatListRows(list, noUpdates, list.rows[0], noneHidden))).toEqual(['loaded']);
    expect(
      keys(flatListRows(list, noUpdates, row('open', { archived: true }), noneHidden)),
    ).toEqual(['loaded']);
  });

  it('drops a row pinned since the list was read', () => {
    const list = { rows: [row('a'), row('b')], loadedRefresh: 1 };
    const pinned = row('a', { pinnedAt: '2026-09-02T10:00:00Z' });
    const updates = new Map([['a', { row: pinned, refresh: 2 }]]);
    expect(keys(flatListRows(list, updates, undefined, noneHidden))).toEqual(['b']);
  });
});

describe('pinnedListRows', () => {
  it('lists pinned, unarchived, unhidden rows by pin', () => {
    const pinnedList = {
      rows: [
        row('early', { pinnedAt: '2026-09-01T10:00:00Z' }),
        row('late', { pinnedAt: '2026-09-03T10:00:00Z' }),
        row('archived', { pinnedAt: '2026-09-04T10:00:00Z', archived: true }),
        row('hidden', { pinnedAt: '2026-09-04T10:00:00Z' }),
      ],
      loadedRefresh: 1,
    };
    expect(keys(pinnedListRows(pinnedList, noUpdates, undefined, new Set(['hidden'])))).toEqual([
      'late',
      'early',
    ]);
  });

  it('adds the open conversation only when it is pinned and not archived', () => {
    const pinnedList = {
      rows: [row('loaded', { pinnedAt: '2026-09-01T10:00:00Z' })],
      loadedRefresh: 1,
    };
    const open = row('open', { pinnedAt: '2026-09-02T10:00:00Z' });
    expect(keys(pinnedListRows(pinnedList, noUpdates, open, noneHidden))).toEqual([
      'open',
      'loaded',
    ]);
    expect(keys(pinnedListRows(pinnedList, noUpdates, row('open'), noneHidden))).toEqual([
      'loaded',
    ]);
    expect(
      keys(
        pinnedListRows(
          pinnedList,
          noUpdates,
          row('open', { pinnedAt: '2026-09-02T10:00:00Z', archived: true }),
          noneHidden,
        ),
      ),
    ).toEqual(['loaded']);
  });

  it('shows a row pinned since the list was read', () => {
    const pinned = row('a', { pinnedAt: '2026-09-02T10:00:00Z' });
    const updates = new Map([['a', { row: pinned, refresh: 2 }]]);
    expect(
      keys(pinnedListRows({ rows: [], loadedRefresh: 1 }, updates, undefined, noneHidden)),
    ).toEqual(['a']);
  });
});
