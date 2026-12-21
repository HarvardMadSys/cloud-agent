'use client';

import { useCallback, useSyncExternalStore } from 'react';

// Whether the Trajectory's execution overview is open as the full card or
// folded to its one-line strip. Folded by default, so the step list has the
// height; the reader's choice is kept in this browser, as the sidebar's open
// or closed state is, and shared with every tab.

export const OVERVIEW_EXPANDED_STORAGE_KEY = 'agents.trajectory.overview.expanded';

const listeners = new Set<() => void>();
/** A choice the browser would not store, kept for the rest of this visit. */
let unsaved: boolean | null = null;

function notify(): void {
  for (const listener of listeners) listener();
}

function handleStorage(event: StorageEvent): void {
  if (event.key !== null && event.key !== OVERVIEW_EXPANDED_STORAGE_KEY) return;
  // Another tab's saved choice replaces one this tab could only hold in memory.
  unsaved = null;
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

function read(): boolean {
  if (unsaved !== null) return unsaved;
  try {
    return window.localStorage.getItem(OVERVIEW_EXPANDED_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

/** Whether the overview is open, folded until the reader opens it, and the way to change it. */
export function useOverviewExpanded(): [boolean, (expanded: boolean) => void] {
  const expanded = useSyncExternalStore(subscribe, read, () => false);
  const update = useCallback((next: boolean) => {
    try {
      window.localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, next ? '1' : '0');
      unsaved = null;
    } catch {
      unsaved = next;
    }
    notify();
  }, []);
  return [expanded, update];
}
