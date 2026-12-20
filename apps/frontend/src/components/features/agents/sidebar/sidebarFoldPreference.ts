'use client';

import { useCallback, useSyncExternalStore } from 'react';

// Whether the task list folds away when a run's sandbox starts. The list keeps
// the layout its reader left it in unless they turn this on in My Settings:
// a list that closed by itself hid the other running tasks and moved the page
// under the reader. Saved per account in this browser, like the keyboard
// shortcuts, and shared with every tab.

const KEY_PREFIX = 'agents.sidebar.fold-on-start.';

export function sidebarFoldStorageKey(userId: string): string {
  return `${KEY_PREFIX}${encodeURIComponent(userId)}`;
}

const listeners = new Set<() => void>();
/** A choice the browser would not store, kept for the rest of this visit. */
const unsaved = new Map<string, boolean>();

function notify(): void {
  for (const listener of listeners) listener();
}

function handleStorage(event: StorageEvent): void {
  if (event.key !== null && !event.key.startsWith(KEY_PREFIX)) return;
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
    return window.localStorage.getItem(key) === '1';
  } catch {
    return false;
  }
}

/** The account's choice, off until it is turned on, and the way to change it. */
export function useSidebarFoldPreference(userId?: string): [boolean, (fold: boolean) => void] {
  const key = userId ? sidebarFoldStorageKey(userId) : null;
  const fold = useSyncExternalStore(
    subscribe,
    () => (key ? read(key) : false),
    () => false,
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
  return [fold, update];
}
