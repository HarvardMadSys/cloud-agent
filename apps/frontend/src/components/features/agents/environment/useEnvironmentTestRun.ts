import { useEffect } from 'react';
import { getEnvironmentRun } from '@/lib/api/environments';
import type { EnvironmentRun } from '@/lib/api/environments';
import { pollWhileVisible } from '@/lib/visiblePolling';
import { ACTIVE_STATES } from './EnvironmentStatus';

/** A run read each second, one read at a time, while it works or still holds its host. */
const runToWatch = (run: EnvironmentRun | null) =>
  run && (ACTIVE_STATES.includes(run.state) || (run.cleanup_complete === false && run.host))
    ? run.id
    : null;

/**
 * Keeps the environment dialog's test run current: reads it again each second,
 * while the page is shown, until it has finished and given back its host.
 * `setRun` and `fail` are the dialog's own.
 */
export function useEnvironmentTestRun(
  run: EnvironmentRun | null,
  setRun: (run: EnvironmentRun) => void,
  fail: (cause: unknown) => void,
) {
  const watchedRun = runToWatch(run);
  useEffect(() => {
    if (!watchedRun) return;
    return pollWhileVisible(async (signal) => {
      const next = await getEnvironmentRun(watchedRun, signal).catch((cause) => {
        if (!signal.aborted) fail(cause);
        return null;
      });
      if (next && !signal.aborted) setRun(next);
      return 1000;
    }, 1000);
  }, [watchedRun, setRun, fail]);
}
