import { useEffect } from 'react';
import { whenIdle } from '@/lib/whenIdle';

/**
 * Reads what the settings pages open with, once Settings is on screen and the browser is idle, so
 * that a first click on one shows it at once. Leaving Settings sends no more.
 */
export function usePreloadedSettings(account: string | undefined): void {
  useEffect(() => {
    if (!account) return undefined;
    let left = false;
    let stop = () => {};
    const cancel = whenIdle(() => {
      import('./settingsPreload').then(
        ({ preloadSettings }) => {
          if (!left) stop = preloadSettings(account);
        },
        // Without it, each page reads for itself as it opens.
        () => undefined,
      );
    });
    return () => {
      left = true;
      cancel();
      stop();
    };
  }, [account]);
}
