// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { deletedAt, keepSideChat, markSideChatDeleted, sideChatKeys } from './sideChatStorage';

const keyOf = (id: string) => sideChatKeys('me', 'main', id).session;

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  vi.useFakeTimers();
});
afterEach(() => void vi.useRealTimers());

const DAY = 24 * 60 * 60 * 1000;

function deleteMany(count: number, at: number) {
  for (let deleted = 0; deleted < count; deleted += 1) {
    vi.setSystemTime(at + deleted);
    markSideChatDeleted(keyOf(`gone-${at + deleted}`));
  }
}

it('drops old marks of deleted side chats once there are many, and never another record', () => {
  keepSideChat('me', 'main', 'living', {
    anchorJobId: 'anchor',
    sandboxId: 'box',
    jobId: 'job',
    threadId: 'thread',
    reviewSent: false,
  });
  localStorage.setItem(keyOf('unreadable'), '{bad');

  deleteMany(130, 1_000);
  // A window may still have the tab of any of them open.
  expect(localStorage.length).toBe(132);

  deleteMany(1, 1_000 + 8 * DAY);
  expect(localStorage.length).toBe(102);
  expect(localStorage.getItem(keyOf('gone-1030'))).toBeNull();
  expect(deletedAt(localStorage.getItem(keyOf('gone-1031')))).toBe(1_031);
  expect(deletedAt(localStorage.getItem(keyOf('living')))).toBe(0);
  expect(localStorage.getItem(keyOf('unreadable'))).toBe('{bad');
});

it('drops what was typed in a deleted side chat, and in no other', () => {
  const [gone, other] = ['gone', 'other'].map((id) => sideChatKeys('me', 'main', id));
  sessionStorage.setItem(gone.draft, 'never sent');
  sessionStorage.setItem(other.draft, 'still wanted');

  markSideChatDeleted(gone.session);

  expect(sessionStorage.getItem(gone.draft)).toBeNull();
  expect(sessionStorage.getItem(other.draft)).toBe('still wanted');
});
