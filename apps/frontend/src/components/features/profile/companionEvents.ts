import type { CompanionName } from '@/lib/api/companions';

/*
 * What the companions tell the rest of the page: that their shelf is open, and that one was
 * chosen. Nimbo follows both (`nimbo/sources/companions.ts`). No part of a page's first load.
 */

let shelf: HTMLElement | null = null;
const watchers = new Set<() => void>();
const listeners = new Set<(companion: CompanionName) => void>();

/** The open shelf, once it is in its place. */
export const openShelf = () => shelf;

export function onShelf(watcher: () => void): () => void {
  watchers.add(watcher);
  return () => watchers.delete(watcher);
}

/** Tells that `panel` is open in its place, until the returned function is called. */
export function announceShelf(panel: HTMLElement): () => void {
  const tell = (next: HTMLElement | null) => {
    shelf = next;
    watchers.forEach((watcher) => watcher());
  };
  tell(panel);
  return () => {
    if (shelf === panel) tell(null);
  };
}

/** Called with each companion an owner chooses, once the server has it. */
export function onCompanionChosen(listener: (companion: CompanionName) => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function announceCompanionChosen(companion: CompanionName): void {
  listeners.forEach((listener) => listener(companion));
}
