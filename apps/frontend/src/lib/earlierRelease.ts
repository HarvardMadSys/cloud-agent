import { useSyncExternalStore } from 'react';

let earlier = false;
const listeners = new Set<() => void>();

/**
 * A part of this page could not be loaded, and the server runs another release than the page's.
 * Trying again may never help then, and a reload does.
 */
export function setPageIsEarlier(value = true): void {
  earlier = value;
  for (const listener of listeners) listener();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => void listeners.delete(listener);
}

export function usePageIsEarlier(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => earlier,
    () => false,
  );
}
