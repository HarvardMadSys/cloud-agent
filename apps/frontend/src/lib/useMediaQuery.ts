'use client';

import { useCallback, useSyncExternalStore } from 'react';

/**
 * Whether the query matches, from the first drawing on and as it changes. False on the server and
 * where `matchMedia` is missing.
 */
export function useMediaQuery(media: string): boolean {
  const subscribe = useCallback(
    (changed: () => void) => {
      const query = window.matchMedia?.(media);
      query?.addEventListener('change', changed);
      return () => query?.removeEventListener('change', changed);
    },
    [media],
  );
  return useSyncExternalStore(
    subscribe,
    () => window.matchMedia?.(media).matches ?? false,
    () => false,
  );
}
