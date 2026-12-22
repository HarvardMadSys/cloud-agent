import { useSyncExternalStore } from 'react';
import { vi } from 'vitest';

const listeners = new Set<() => void>();

/** Stands in for the router's query: `set` re-renders the mounted page. */
export const search = {
  value: '',
  set(next: string) {
    search.value = next;
    for (const listener of listeners) listener();
  },
};

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** For `vi.mock('next/navigation', ...)`. */
export function navigationMock() {
  return {
    useSearchParams: () => new URLSearchParams(useSyncExternalStore(subscribe, () => search.value)),
  };
}

/** Clears the query and has it follow what the page writes to the address bar. */
export function followAddressBar() {
  search.value = '';
  const replace = window.history.replaceState.bind(window.history);
  vi.spyOn(window.history, 'replaceState').mockImplementation((data, unused, url) => {
    replace(data, unused, url);
    search.set(window.location.search);
  });
}
