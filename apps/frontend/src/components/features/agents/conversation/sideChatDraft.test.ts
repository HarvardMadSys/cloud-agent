// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useComposerDraftStore } from '../composer/useComposerDraft';
import { sideChatDrafts } from './sideChatDraft';
import { clearSideChatDrafts, sideChatKeys } from './sideChatStorage';

const key = sideChatKeys('owner', 'main', 'side-chat-1').draft;
/** The draft of a side chat, as its pane opens it. */
function open(userId: string | undefined = 'owner', tabId = 'side-chat-1') {
  const place = sideChatDrafts(tabId);
  const { result } = renderHook(() => useComposerDraftStore({ userId, threadId: 'main', place }));
  return result.current;
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe('sideChatDrafts', () => {
  it('keeps the draft of each side chat in the browser tab', () => {
    open().setValue('Why keep the files?');
    expect(open().capture().value).toBe('Why keep the files?');
    expect(open('owner', 'side-chat-2').capture().value).toBe('');
    expect(open('other').capture().value).toBe('');
    expect(sessionStorage.getItem(key)).not.toBeNull();
    expect(localStorage).toHaveLength(0);
  });

  it('keeps nothing when signed out', () => {
    open('').setValue('Why keep the files?');
    expect(sessionStorage).toHaveLength(0);
    expect(localStorage).toHaveLength(0);
  });

  it('forgets a draft when its account signs out, on screen and saved', () => {
    const draft = open();
    const others = open('other');
    draft.setValue('Why keep the files?');
    others.setValue('Not theirs');
    act(() => clearSideChatDrafts('owner'));
    expect(draft.capture().value).toBe('');
    expect(sessionStorage.getItem(key)).toBeNull();
    expect(others.capture().value).toBe('Not theirs');
  });
});

describe('a draft saved as its bare text', () => {
  // Some text is JSON as well, and not one of these is a draft the store has saved.
  it.each(['Why keep the files?', '42', 'null', '{"version":2}'])('is read: %s', (text) => {
    sessionStorage.setItem(key, text);
    expect(open().capture().value).toBe(text);
  });

  it('is read when storage is full, and goes with its message', () => {
    sessionStorage.setItem(key, 'Why keep the files?');
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('full');
    });
    const draft = open();
    expect(draft.capture().value).toBe('Why keep the files?');
    act(() => draft.acknowledge(draft.capture()));
    expect(draft.capture().value).toBe('');
  });

  it('is changed like any other', () => {
    sessionStorage.setItem(key, 'Why keep the files?');
    open().setValue('And the logs?');
    expect(open().capture().value).toBe('And the logs?');
  });
});

it('keeps a draft in memory when storage cannot be read', () => {
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
    throw new Error('blocked');
  });
  const draft = open();
  draft.setValue('Why keep the files?');
  expect(draft.capture().value).toBe('Why keep the files?');
});
