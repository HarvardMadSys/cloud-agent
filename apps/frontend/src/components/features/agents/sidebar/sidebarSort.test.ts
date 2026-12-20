import { describe, expect, it } from 'vitest';

import { jobRow } from '@/test/agentJobs';
import { byPinnedThenRecent, byRecentActivity } from './sidebarSort';
import { conversationRow } from './useConversationList';

function row(id: string, lastActivityAt: string | null, pinnedAt: string | null = null) {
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
    archived: false,
    last_activity_at: lastActivityAt,
  });
}

const keys = (rows: { key: string }[]) => rows.map((item) => item.key);

describe('byRecentActivity', () => {
  it('puts the newest activity first', () => {
    const rows = [
      row('old', '2026-09-01T10:00:00Z'),
      row('new', '2026-09-03T10:00:00Z'),
      row('middle', '2026-09-02T10:00:00Z'),
    ];
    expect(keys(rows.sort(byRecentActivity))).toEqual(['new', 'middle', 'old']);
  });

  it('puts a row without a readable time last and keeps ties in their order', () => {
    const rows = [
      row('none', null),
      row('unreadable', 'not a date'),
      row('dated', '2026-09-01T10:00:00Z'),
      row('same', '2026-09-01T10:00:00Z'),
    ];
    expect(keys(rows.sort(byRecentActivity))).toEqual(['dated', 'same', 'none', 'unreadable']);
  });
});

describe('byPinnedThenRecent', () => {
  it('puts pinned rows first, the newest pin first, and then the rest by activity', () => {
    const rows = [
      row('recent', '2026-09-05T10:00:00Z'),
      row('pinned-early', '2026-09-01T10:00:00Z', '2026-09-02T10:00:00Z'),
      row('older', '2026-09-04T10:00:00Z'),
      row('pinned-late', '2026-09-01T10:00:00Z', '2026-09-03T10:00:00Z'),
    ];
    expect(keys(rows.sort(byPinnedThenRecent))).toEqual([
      'pinned-late',
      'pinned-early',
      'recent',
      'older',
    ]);
  });

  it('orders rows pinned at the same time by activity', () => {
    const pinnedAt = '2026-09-02T10:00:00Z';
    const rows = [
      row('quiet', '2026-09-01T10:00:00Z', pinnedAt),
      row('busy', '2026-09-03T10:00:00Z', pinnedAt),
    ];
    expect(keys(rows.sort(byPinnedThenRecent))).toEqual(['busy', 'quiet']);
  });
});
