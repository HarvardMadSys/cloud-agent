import { useEffect } from 'react';

/**
 * Reads what the Usage page opens on, once a link to it is on screen in the account menu, so that a
 * click shows it at once. The reads load with this and not with the shell, which every page has.
 */
export function usePreloadedUsage(account: string | undefined): void {
  useEffect(() => {
    if (!account) return undefined;
    let left = false;
    import('./usageReads').then(
      ({ preloadUsage }) => {
        if (!left) preloadUsage(account);
      },
      // Without it, the page reads for itself as it opens.
      () => undefined,
    );
    return () => {
      left = true;
    };
  }, [account]);
}
