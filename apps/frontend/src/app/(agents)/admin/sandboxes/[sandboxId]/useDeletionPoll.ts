import { useEffect } from 'react';

import { getAdminSandboxTrajectory } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';
import { pollWhileVisible } from '@/lib/visiblePolling';

import { SANDBOX_EVENTS } from '../../reads/sandboxes';
import { accessDenied } from '../../shared';

import { mergeRefresh } from './trajectoryEvents';
import type { SandboxTrajectoryState } from './useSandboxTrajectory';

const DELETE_POLL_MS = 3_000;

/**
 * While a deletion is in progress and access has not been refused, reads the
 * first page of the trajectory every `DELETE_POLL_MS` while the page is
 * visible, one read at a time, and merges it into the loaded trajectory.
 */
export function useDeletionPoll(
  sandboxId: string,
  deletionPending: boolean,
  {
    denied,
    setTrajectory,
    setLoadError,
    setOutdated,
    setDenied,
  }: Pick<
    SandboxTrajectoryState,
    'denied' | 'setTrajectory' | 'setLoadError' | 'setOutdated' | 'setDenied'
  >,
): void {
  useEffect(() => {
    if (!deletionPending || denied) return undefined;
    return pollWhileVisible(async (signal) => {
      try {
        const next = await getAdminSandboxTrajectory(sandboxId, { limit: SANDBOX_EVENTS }, signal);
        if (signal.aborted) return DELETE_POLL_MS;
        setTrajectory((current) => mergeRefresh(current, next));
        setLoadError(null);
        setOutdated(false);
      } catch (cause) {
        if (signal.aborted) return DELETE_POLL_MS;
        if (accessDenied(cause)) {
          setTrajectory(null);
          setDenied(true);
        } else {
          setLoadError(`Deletion status refresh failed. ${getErrorMessage(cause)}`);
        }
      }
      return DELETE_POLL_MS;
    }, DELETE_POLL_MS);
  }, [deletionPending, denied, sandboxId, setTrajectory, setLoadError, setOutdated, setDenied]);
}
