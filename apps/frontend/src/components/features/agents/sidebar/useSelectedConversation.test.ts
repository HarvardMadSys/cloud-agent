import { describe, expect, it } from 'vitest';

import { jobRow } from '@/test/agentJobs';
import type { SidebarPinUpdate } from './SidebarRows';
import { conversationRow, type SidebarConversation } from './useConversationList';
import { currentConversation, type SelectedConversation } from './useSelectedConversation';

function row(thread: string, jobIds: string[], pinnedAt: string | null = null) {
  const item = conversationRow({
    job: jobRow({
      id: jobIds[0],
      thread_id: thread,
      turn_no: 1,
      repo: 'owner/repo',
      task_prompt: thread,
      state: 'succeeded',
      pinned_at: pinnedAt,
    }),
    title: thread,
    archived: false,
    last_activity_at: '2026-09-01T10:00:00Z',
  });
  item.jobIds = jobIds;
  return item;
}

const noUpdates = new Map<string, SidebarPinUpdate>();
const empty = { rows: [] as SidebarConversation[] };

function current(fields: Partial<Parameters<typeof currentConversation>[0]>) {
  return currentConversation({
    selected: null,
    pathname: '/job-2',
    userId: 'user-a',
    pinUpdates: noUpdates,
    pinnedList: empty,
    list: empty,
    knownRows: new Map(),
    ...fields,
  });
}

describe('currentConversation', () => {
  const read = row('thread-a', ['job-1', 'job-2']);
  const selected: SelectedConversation = {
    path: '/job-2',
    userId: 'user-a',
    row: read,
    refresh: 3,
  };

  it('takes the conversation read for this route and user before a loaded one', () => {
    const loaded = row('thread-a', ['job-2']);
    expect(current({ selected, list: { rows: [loaded] } })).toBe(read);
  });

  it('applies a pin set after the read', () => {
    const pinned = row('thread-a', ['job-1'], '2026-09-02T10:00:00Z');
    const updates = new Map([['thread-a', { row: pinned, refresh: 4 }]]);
    expect(current({ selected, pinUpdates: updates })?.job.pinnedAt).toBe('2026-09-02T10:00:00Z');
    const older = new Map([['thread-a', { row: pinned, refresh: 3 }]]);
    expect(current({ selected, pinUpdates: older })?.job.pinnedAt).toBeNull();
  });

  it('ignores a read for another route or another user', () => {
    expect(current({ selected: { ...selected, path: '/job-9' } })).toBeUndefined();
    expect(current({ selected: { ...selected, userId: 'user-b' } })).toBeUndefined();
  });

  it('falls back to a loaded row holding the route job, pinned rows first, then a known row', () => {
    const pinned = row('thread-p', ['job-2'], '2026-09-02T10:00:00Z');
    const flat = row('thread-f', ['job-2']);
    const known = row('thread-k', ['job-1', 'job-2']);
    const knownRows = new Map([[known.key, known]]);
    expect(current({ pinnedList: { rows: [pinned] }, list: { rows: [flat] }, knownRows })).toBe(
      pinned,
    );
    expect(current({ list: { rows: [flat] }, knownRows })).toBe(flat);
    expect(current({ knownRows })).toBe(known);
    expect(current({ pathname: '/job-3', knownRows })).toBeUndefined();
  });
});
