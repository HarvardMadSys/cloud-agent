'use client';

import { useCallback, useSyncExternalStore } from 'react';

// Choices kept per account in this browser and shared with every tab.

type Setting<T> = [T, (change: (current: T) => T) => void];

/** One stored choice; `parse` reads the saved text, null when the account made none. */
export function accountSetting<T>(
  keyPrefix: string,
  parse: (saved: string | null) => T,
  format: (value: T) => string,
) {
  const storageKey = (userId: string) => `${keyPrefix}${encodeURIComponent(userId)}`;
  const initial = parse(null);
  const listeners = new Set<() => void>();
  /** A choice the browser would not store, kept for the rest of this visit. */
  const unsaved = new Map<string, string>();
  /** The last text read of each key with its value, which keeps its identity until that changes. */
  const parsed = new Map<string, { saved: string | null; value: T }>();

  function notify(): void {
    for (const listener of listeners) listener();
  }

  function handleStorage(event: StorageEvent): void {
    if (event.key !== null && !event.key.startsWith(keyPrefix)) return;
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

  function read(key: string): T {
    let saved = unsaved.get(key) ?? null;
    try {
      saved ??= window.localStorage.getItem(key);
    } catch {}
    const last = parsed.get(key);
    if (last?.saved === saved) return last.value;
    const value = parse(saved);
    parsed.set(key, { saved, value });
    return value;
  }

  function useSetting(userId?: string): Setting<T> {
    const key = userId ? storageKey(userId) : null;
    const value = useSyncExternalStore(
      subscribe,
      () => (key ? read(key) : initial),
      () => initial,
    );
    const update = useCallback(
      (change: (current: T) => T) => {
        if (!key) return;
        const saved = format(change(read(key)));
        try {
          window.localStorage.setItem(key, saved);
          unsaved.delete(key);
        } catch {
          unsaved.set(key, saved);
        }
        notify();
      },
      [key],
    );
    return [value, update];
  }

  return { storageKey, useSetting };
}

/** An on or off choice, `initial` until the account makes one. */
export function accountFlag(keyPrefix: string, initial: boolean) {
  const { storageKey, useSetting } = accountSetting(
    keyPrefix,
    (saved) => saved === '1' || (saved !== '0' && initial),
    (on) => (on ? '1' : '0'),
  );
  function useFlag(userId?: string): [boolean, (next: boolean) => void] {
    const [flag, update] = useSetting(userId);
    return [flag, useCallback((next: boolean) => update(() => next), [update])];
  }
  return { storageKey, useFlag };
}
