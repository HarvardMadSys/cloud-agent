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

const fromAddress = () => search.set(window.location.search);

/** Clears the query and has it follow the address bar: what the page writes, Back and Forward. */
export function followAddressBar() {
  search.value = '';
  for (const method of ['replaceState', 'pushState'] as const) {
    const write = window.history[method].bind(window.history);
    vi.spyOn(window.history, method).mockImplementation((data, unused, url) => {
      write(data, unused, url);
      fromAddress();
    });
  }
  window.addEventListener('popstate', fromAddress);
}
