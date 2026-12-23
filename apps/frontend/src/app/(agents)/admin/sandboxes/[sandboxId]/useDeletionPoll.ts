import { useEffect } from 'react';

import { getAdminSandboxTrajectory } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';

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
    if (!deletionPending || denied) return;
    let request: AbortController | null = null;

    async function poll() {
      if (request || document.hidden) return;
      const controller = new AbortController();
      request = controller;
      try {
        const next = await getAdminSandboxTrajectory(
          sandboxId,
          { limit: SANDBOX_EVENTS },
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setTrajectory((current) => mergeRefresh(current, next));
        setLoadError(null);
        setOutdated(false);
      } catch (cause) {
        if (controller.signal.aborted) return;
        if (accessDenied(cause)) {
          setTrajectory(null);
          setDenied(true);
        } else {
          setLoadError(`Deletion status refresh failed. ${getErrorMessage(cause)}`);
        }
      } finally {
        if (request === controller) request = null;
      }
    }

    const timer = setInterval(() => void poll(), DELETE_POLL_MS);
    return () => {
      clearInterval(timer);
      request?.abort();
    };
  }, [deletionPending, denied, sandboxId, setTrajectory, setLoadError, setOutdated, setDenied]);
}
