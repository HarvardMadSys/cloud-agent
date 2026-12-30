import { useEffect } from 'react';

import { getAdminSandboxHistory } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';
import { pollWhileVisible } from '@/lib/visiblePolling';

import { SANDBOX_EVENTS } from '../../reads/sandboxes';
import { accessDenied, notFound } from '../../shared';

import { mergeRefresh } from './historyEvents';
import type { SandboxHistoryState } from './useSandboxHistory';

const DELETE_POLL_MS = 3_000;

/**
 * While a deletion is in progress and access has not been refused, reads the
 * first page of the history every `DELETE_POLL_MS` while the page is
 * visible, one read at a time, and merges it into the loaded history.
 */
export function useDeletionPoll(
  sandboxId: string,
  deletionPending: boolean,
  {
    denied,
    setHistory,
    setLoadError,
    setOutdated,
    setGone,
    setDenied,
  }: Pick<
    SandboxHistoryState,
    'denied' | 'setHistory' | 'setLoadError' | 'setOutdated' | 'setGone' | 'setDenied'
  >,
): void {
  useEffect(() => {
    if (!deletionPending || denied) return undefined;
    return pollWhileVisible(async (signal) => {
      try {
        const next = await getAdminSandboxHistory(sandboxId, { limit: SANDBOX_EVENTS }, signal);
        if (signal.aborted) return DELETE_POLL_MS;
        setHistory((current) => mergeRefresh(current, next));
        setLoadError(null);
        setOutdated(false);
      } catch (cause) {
        if (signal.aborted) return DELETE_POLL_MS;
        if (accessDenied(cause)) {
          setHistory(null);
          setDenied(true);
        } else {
          setLoadError(`Deletion status refresh failed. ${getErrorMessage(cause)}`);
          if (notFound(cause)) setGone(true);
        }
      }
      return DELETE_POLL_MS;
    }, DELETE_POLL_MS);
  }, [
    deletionPending,
    denied,
    sandboxId,
    setHistory,
    setLoadError,
    setOutdated,
    setGone,
    setDenied,
  ]);
}
