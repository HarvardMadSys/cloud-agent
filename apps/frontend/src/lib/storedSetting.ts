'use client';

import { useCallback, useState, useSyncExternalStore } from 'react';

// Choices kept in this browser: `accountSetting` and `accountFlag` per account and shared with
// every tab, `browserSetting` and `browserFlag` for whoever uses it.

type Parse<T> = (saved: string | null) => T;
type Setting<T> = [T, (change: (current: T) => T) => void];

/** Choices the browser would not store, kept for the rest of this visit. */
const unsaved = new Map<string, string>();

function readText(key: string): string | null {
  const kept = unsaved.get(key);
  if (kept !== undefined) return kept;
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function keepText(key: string, text: string): void {
  try {
    window.localStorage.setItem(key, text);
    unsaved.delete(key);
  } catch {
    unsaved.set(key, text);
  }
}

/**
 * One stored choice; `parse` reads the saved text, null when the account made none. A change that
 * returns what it was given stores nothing.
 */
export function accountSetting<T>(
  keyPrefix: string,
  parse: Parse<T>,
  format: (value: T) => string,
) {
  const storageKey = (userId: string) => `${keyPrefix}${encodeURIComponent(userId)}`;
  const initial = parse(null);
  const listeners = new Set<() => void>();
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
    const saved = readText(key);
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
        const current = read(key);
        const next = change(current);
        if (next === current) return;
        keepText(key, format(next));
        notify();
      },
      [key],
    );
    return [value, update];
  }

  return { storageKey, useSetting };
}

const parseFlag = (initial: boolean) => (saved: string | null) =>
  saved === '1' || (saved !== '0' && initial);
const formatFlag = (on: boolean) => (on ? '1' : '0');

/** An on or off choice, `initial` until the account makes one. */
export function accountFlag(keyPrefix: string, initial: boolean) {
  const { storageKey, useSetting } = accountSetting(keyPrefix, parseFlag(initial), formatFlag);
  function useFlag(userId?: string): [boolean, (next: boolean) => void] {
    const [flag, update] = useSetting(userId);
    return [flag, useCallback((next: boolean) => update(() => next), [update])];
  }
  return { storageKey, useFlag };
}

/**
 * One stored choice for every account in this browser. Its hook gives the choice as it was when
 * first drawn: after that only a change made there moves it, so another tab cannot shift the page
 * under a reader of this one. It reads the store as it draws, so nothing the server draws uses it.
 */
export function browserSetting<T>(key: string, parse: Parse<T>, format: (value: T) => string) {
  return function useBrowserSetting(): [T, (next: T) => void] {
    const [value, setValue] = useState(() => parse(readText(key)));
    const choose = useCallback((next: T) => {
      setValue(() => next);
      keepText(key, format(next));
    }, []);
    return [value, choose];
  };
}

/** An on or off choice for every account in this browser, off until one is made. */
export const browserFlag = (key: string) => browserSetting(key, parseFlag(false), formatFlag);
