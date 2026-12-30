import { useSyncExternalStore } from 'react';
import { vi } from 'vitest';

function listen(told: () => void) {
  const { pushState, replaceState } = window.history;
  const telling = (change: typeof pushState) =>
    function tell(...given: Parameters<typeof pushState>) {
      change.apply(window.history, given);
      told();
    };
  window.history.pushState = telling(pushState);
  window.history.replaceState = telling(replaceState);
  window.addEventListener('popstate', told);
  return () => {
    window.history.pushState = pushState;
    window.history.replaceState = replaceState;
    window.removeEventListener('popstate', told);
  };
}

/** In place of `next/navigation`: the address is that of the window, as `pushState` changes it. */
export const windowNavigation = {
  usePathname: () => useSyncExternalStore(listen, () => window.location.pathname),
  useSearchParams: () => new URLSearchParams(window.location.search),
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
};
