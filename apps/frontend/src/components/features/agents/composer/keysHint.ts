'use client';

import { useCallback, useSyncExternalStore } from 'react';

// "Enter to run · Shift + Enter for a new line" under the new-task box is for
// someone still learning the box. It shows until the account has started
// `KEYS_LEARNED` tasks from that box in this browser, and then no more. The box
// is still described by it, for a screen reader. Kept per account in this
// browser, like the sidebar's preferences.

const KEY_PREFIX = 'agents.composer.keys-hint.';

/** Tasks started from the box after which its keys hint is no longer shown. */
export const KEYS_LEARNED = 3;

export function keysHintStorageKey(userId: string): string {
  return `${KEY_PREFIX}${encodeURIComponent(userId)}`;
}

function runs(key: string | null): number {
  if (!key) return 0;
  try {
    const count = Number(window.localStorage.getItem(key));
    return Number.isInteger(count) && count > 0 ? count : 0;
  } catch {
    return 0;
  }
}

/** Another tab's count. This tab's own is read again when the page is next drawn. */
function subscribe(onChange: () => void): () => void {
  window.addEventListener('storage', onChange);
  return () => window.removeEventListener('storage', onChange);
}

/**
 * Whether the keys hint shows, and the way to count a task started from the
 * box. The count is saved without drawing the page again: the task page is
 * opening, and the hint going first would move the box under the reader.
 */
export function useKeysHint(userId?: string): { shown: boolean; counted: () => void } {
  const key = userId ? keysHintStorageKey(userId) : null;
  const count = useSyncExternalStore(
    subscribe,
    () => runs(key),
    () => 0,
  );
  const counted = useCallback(() => {
    if (!key) return;
    try {
      window.localStorage.setItem(key, String(runs(key) + 1));
    } catch {
      // A browser that keeps nothing shows the hint on every visit.
    }
  }, [key]);
  return { shown: count < KEYS_LEARNED, counted };
}
