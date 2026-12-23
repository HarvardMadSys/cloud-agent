import { useEffect } from 'react';
import { readAheadWhenIdle } from '@/lib/query/readAheadWhenIdle';

const load = () => import('./settingsPreload').then(({ preloadSettings }) => preloadSettings);

/**
 * Reads what the settings pages open with, once Settings is on screen and the browser is idle, so
 * that a first click on one shows it at once. Leaving Settings sends no more.
 */
export function usePreloadedSettings(account: string | undefined): void {
  useEffect(() => (account ? readAheadWhenIdle(load, account) : undefined), [account]);
}
