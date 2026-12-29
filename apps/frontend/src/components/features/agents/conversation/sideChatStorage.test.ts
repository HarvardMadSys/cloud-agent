// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { deletedAt, keepSideChat, markSideChatDeleted, sideChatKeys } from './sideChatStorage';

const keyOf = (id: string) => sideChatKeys('me', 'main', id).session;

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers();
});
afterEach(() => void vi.useRealTimers());

it('keeps the newest marks of deleted side chats, and every record of one that is there', () => {
  keepSideChat('me', 'main', 'living', {
    anchorJobId: 'anchor',
    sandboxId: 'box',
    jobId: 'job',
    threadId: 'thread',
    reviewSent: false,
  });
  localStorage.setItem(keyOf('unreadable'), '{bad');

  for (let deleted = 0; deleted < 130; deleted += 1) {
    vi.setSystemTime(1_000 + deleted);
    markSideChatDeleted(keyOf(`gone-${deleted}`));
  }

  expect(localStorage.length).toBe(102);
  expect(localStorage.getItem(keyOf('gone-29'))).toBeNull();
  expect(deletedAt(localStorage.getItem(keyOf('gone-30')))).toBe(1_030);
  expect(deletedAt(localStorage.getItem(keyOf('living')))).toBe(0);
  expect(localStorage.getItem(keyOf('unreadable'))).toBe('{bad');
});
