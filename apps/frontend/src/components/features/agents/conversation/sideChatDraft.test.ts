// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { readSideChatDraft, sideChatDraftKey, storeSideChatDraft } from './sideChatDraft';
import { sideChatKeys } from './sideChatStorage';

const key = sideChatKeys('owner', 'main', 'side-chat-1').draft;

beforeEach(() => {
  sessionStorage.clear();
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe('sideChatDraftKey', () => {
  it("is the signed-in owner's draft key for this conversation and tab", () => {
    expect(sideChatDraftKey('owner', 'main', 'side-chat-1')).toBe(key);
  });

  it('is empty when signed out', () => {
    expect(sideChatDraftKey(undefined, 'main', 'side-chat-1')).toBe('');
  });
});

describe('readSideChatDraft', () => {
  it('reads the kept draft', () => {
    sessionStorage.setItem(key, 'Why keep the files?');
    expect(readSideChatDraft(key)).toBe('Why keep the files?');
  });

  it('is empty when nothing is kept', () => {
    expect(readSideChatDraft(key)).toBe('');
  });

  it('reads nothing without a key', () => {
    const getItem = vi.spyOn(Storage.prototype, 'getItem');
    expect(readSideChatDraft('')).toBe('');
    expect(getItem).not.toHaveBeenCalled();
  });

  it('is empty when storage cannot be read', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(readSideChatDraft(key)).toBe('');
  });
});

describe('storeSideChatDraft', () => {
  it('keeps a draft', () => {
    storeSideChatDraft(key, 'Why keep the files?');
    expect(sessionStorage.getItem(key)).toBe('Why keep the files?');
  });

  it('removes the kept draft once it is empty', () => {
    sessionStorage.setItem(key, 'Why keep the files?');
    storeSideChatDraft(key, '');
    expect(sessionStorage.getItem(key)).toBeNull();
  });

  it('writes nothing without a key', () => {
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    const removeItem = vi.spyOn(Storage.prototype, 'removeItem');
    storeSideChatDraft('', 'Why keep the files?');
    storeSideChatDraft('', '');
    expect(setItem).not.toHaveBeenCalled();
    expect(removeItem).not.toHaveBeenCalled();
  });

  it('keeps going when storage cannot be written', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('full');
    });
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(() => storeSideChatDraft(key, 'Why keep the files?')).not.toThrow();
    expect(() => storeSideChatDraft(key, '')).not.toThrow();
  });
});
