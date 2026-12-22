'use client';

import { useCallback, useSyncExternalStore } from 'react';

// Whether the Trajectory's execution overview is open as the full card or
// folded to its one-line strip. Folded by default, so the step list has the
// height; the reader's choice is kept in this browser, as the sidebar's open
// or closed state is. It is read when the overview is first drawn, and from
// then on only a press here changes it: opening the overview in another tab
// must not push the rows down under a reader in this one.

export const OVERVIEW_EXPANDED_STORAGE_KEY = 'agents.trajectory.overview.expanded';

const listeners = new Set<() => void>();
/** The choice in use, while an overview is drawn; kept for the visit where it cannot be stored. */
let choice: { expanded: boolean; stored: boolean } | null = null;

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && choice?.stored) choice = null;
  };
}

function stored(): boolean {
  try {
    return window.localStorage.getItem(OVERVIEW_EXPANDED_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

function read(): boolean {
  choice ??= { expanded: stored(), stored: true };
  return choice.expanded;
}

/** Whether the overview is open, folded until the reader opens it, and the way to change it. */
export function useOverviewExpanded(): [boolean, (expanded: boolean) => void] {
  const expanded = useSyncExternalStore(subscribe, read, () => false);
  const update = useCallback((next: boolean) => {
    choice = { expanded: next, stored: true };
    try {
      window.localStorage.setItem(OVERVIEW_EXPANDED_STORAGE_KEY, next ? '1' : '0');
    } catch {
      choice.stored = false;
    }
    for (const listener of listeners) listener();
  }, []);
  return [expanded, update];
}
