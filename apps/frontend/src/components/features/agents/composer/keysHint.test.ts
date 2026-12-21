// @vitest-environment jsdom
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { KEYS_LEARNED, keysHintStorageKey, useKeysHint } from './keysHint';

beforeEach(() => localStorage.clear());

describe('useKeysHint', () => {
  it('counts tasks per account and stops showing once the keys are learned', () => {
    const alice = renderHook(() => useKeysHint('alice'));
    expect(alice.result.current.shown).toBe(true);
    for (let run = 0; run < KEYS_LEARNED; run += 1) act(() => alice.result.current.counted());
    expect(localStorage.getItem(keysHintStorageKey('alice'))).toBe(String(KEYS_LEARNED));
    // Counted without drawing the page again: the task page is opening.
    expect(alice.result.current.shown).toBe(true);
    alice.unmount();

    expect(renderHook(() => useKeysHint('alice')).result.current.shown).toBe(false);
    // Another account in the same browser has not learned them yet.
    expect(renderHook(() => useKeysHint('bob')).result.current.shown).toBe(true);
  });

  it('shows the hint for a value it cannot read, and with no account counts nothing', () => {
    localStorage.setItem(keysHintStorageKey('alice'), 'many');
    expect(renderHook(() => useKeysHint('alice')).result.current.shown).toBe(true);

    const nobody = renderHook(() => useKeysHint(undefined));
    act(() => nobody.result.current.counted());
    expect(nobody.result.current.shown).toBe(true);
    expect(localStorage.length).toBe(1);
  });
});
