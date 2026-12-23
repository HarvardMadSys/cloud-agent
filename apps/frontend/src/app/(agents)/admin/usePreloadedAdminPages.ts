import { useEffect } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { readAheadWhenIdle } from '@/lib/query/readAheadWhenIdle';

import { onAdminChanged } from './adminKept';

/** After a change, another often follows, and each makes what was read before it outdated. */
export const CHANGES_SETTLED_MS = 2_000;

const load = () => import('./adminPreload').then(({ preloadAdminPages }) => preloadAdminPages);

/**
 * Reads what the admin pages open with, once Admin is on screen and the browser is idle, so that a
 * first click on one shows it at once, and again after a change has made it outdated. Leaving
 * Admin sends no more.
 */
export function usePreloadedAdminPages(): void {
  const account = useSignedInAccount();
  useEffect(() => {
    if (!account) return undefined;
    let stop = readAheadWhenIdle(load, account);
    let settled: ReturnType<typeof setTimeout> | undefined;
    const ignore = onAdminChanged(() => {
      stop();
      clearTimeout(settled);
      settled = setTimeout(() => {
        stop = readAheadWhenIdle(load, account);
      }, CHANGES_SETTLED_MS);
    });
    return () => {
      ignore();
      clearTimeout(settled);
      stop();
    };
  }, [account]);
}
