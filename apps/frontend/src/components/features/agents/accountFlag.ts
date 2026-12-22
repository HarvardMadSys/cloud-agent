'use client';

import { useCallback, useSyncExternalStore } from 'react';

// An on or off choice kept per account in this browser and shared with every
// tab, such as whether the task list folds as a run starts.

export interface AccountFlag {
  storageKey: (userId: string) => string;
  /** The account's choice, or `initial` until it makes one, and the way to change it. */
  useFlag: (userId?: string) => [boolean, (next: boolean) => void];
}

export function accountFlag(keyPrefix: string, initial: boolean): AccountFlag {
  const storageKey = (userId: string) => `${keyPrefix}${encodeURIComponent(userId)}`;
  const listeners = new Set<() => void>();
  /** A choice the browser would not store, kept for the rest of this visit. */
  const unsaved = new Map<string, boolean>();

  function notify(): void {
    for (const listener of listeners) listener();
  }

  function handleStorage(event: StorageEvent): void {
    if (event.key !== null && !event.key.startsWith(keyPrefix)) return;
    // Another tab's saved choice replaces one this tab could only hold in memory.
    if (event.key === null) unsaved.clear();
    else unsaved.delete(event.key);
    notify();
  }

  function subscribe(listener: () => void): () => void {
    if (listeners.size === 0) window.addEventListener('storage', handleStorage);
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
      if (listeners.size === 0) window.removeEventListener('storage', handleStorage);
    };
  }

  function read(key: string): boolean {
    const held = unsaved.get(key);
    if (held !== undefined) return held;
    try {
      const saved = window.localStorage.getItem(key);
      return saved === '1' || (saved !== '0' && initial);
    } catch {
      return initial;
    }
  }

  function useFlag(userId?: string): [boolean, (next: boolean) => void] {
    const key = userId ? storageKey(userId) : null;
    const flag = useSyncExternalStore(
      subscribe,
      () => (key ? read(key) : initial),
      () => initial,
    );
    const update = useCallback(
      (next: boolean) => {
        if (!key) return;
        try {
          window.localStorage.setItem(key, next ? '1' : '0');
          unsaved.delete(key);
        } catch {
          unsaved.set(key, next);
        }
        notify();
      },
      [key],
    );
    return [flag, update];
  }

  return { storageKey, useFlag };
}
