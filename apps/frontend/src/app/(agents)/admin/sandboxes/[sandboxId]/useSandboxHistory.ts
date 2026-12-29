import { useCallback, useEffect, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { getAdminSandboxHistory, type AdminSandboxHistory } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';

import { useAgainAfterChange } from '../../adminKept';
import { SANDBOX_EVENTS, sandboxHistory } from '../../reads/sandboxes';
import { accessDenied } from '../../shared';

import { mergeEvents, mergeRefresh, orderedEvents } from './historyEvents';

/**
 * The detail page's state for one sandbox. It opens with the first page of the
 * history kept from the last visit, reads that page on mount and after each
 * `setRevision`, reads the next page on `loadMore`, and aborts both the
 * next-page read and the deletion request when the page unmounts. The deletion
 * request's own state is declared here, among the rest, in the order the page
 * has always declared it.
 */
export function useSandboxHistory(sandboxId: string) {
  const account = useSignedInAccount();
  const [history, setHistory] = useState<AdminSandboxHistory | null>(() =>
    sandboxHistory.last(account, sandboxId),
  );
  const [loading, setLoading] = useState(true);
  const [moreLoading, setMoreLoading] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  /** Whether the events shown are ones kept from before, whose read failed. */
  const [outdated, setOutdated] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const [revision, setRevision] = useState(0);
  const moreRequest = useRef<AbortController | null>(null);
  /** The read of the first page under way. */
  const firstRead = useRef<Promise<AdminSandboxHistory | null> | null>(null);
  const actionRequest = useRef<AbortController | null>(null);

  const readFailed = useCallback((cause: unknown) => {
    if (accessDenied(cause)) {
      setHistory(null);
      setDenied(true);
    } else {
      setLoadError(getErrorMessage(cause));
      setOutdated(true);
    }
  }, []);

  useEffect(() => {
    let left = false;
    const again = revision > 0;
    moreRequest.current?.abort();
    moreRequest.current = null;
    setMoreLoading(false);
    setMoreError(null);
    if (again) setHistory(null);
    setLoading(true);
    setLoadError(null);
    setOutdated(false);
    const read = again
      ? sandboxHistory.reread(account, sandboxId)
      : sandboxHistory.read(account, sandboxId);
    firstRead.current = read
      .then((next) => {
        if (left) return null;
        setHistory(next);
        return next;
      })
      .catch((cause: unknown) => {
        if (!left) readFailed(cause);
        return null;
      })
      .finally(() => {
        if (left) return;
        firstRead.current = null;
        setLoading(false);
      });
    return () => {
      left = true;
    };
  }, [account, revision, sandboxId, readFailed]);

  // Beside the read above, and without dropping the later events on screen.
  const [changes, setChanges] = useState(0);
  useAgainAfterChange(() => setChanges((value) => value + 1));
  useEffect(() => {
    if (!changes) return undefined;
    let left = false;
    sandboxHistory.read(account, sandboxId).then(
      (next) => {
        if (left) return;
        setHistory((current) => mergeRefresh(current, next));
        setLoadError(null);
        setOutdated(false);
      },
      (cause: unknown) => {
        if (!left) readFailed(cause);
      },
    );
    return () => {
      left = true;
    };
  }, [account, changes, sandboxId, readFailed]);

  useEffect(
    () => () => {
      moreRequest.current?.abort();
      actionRequest.current?.abort();
    },
    [],
  );

  async function loadMore() {
    if (!history?.next_cursor || moreRequest.current) return;
    const controller = new AbortController();
    moreRequest.current = controller;
    setMoreLoading(true);
    setMoreError(null);
    try {
      // What follows a kept first page would be lost with it once that is read again.
      const first = firstRead.current ? await firstRead.current : null;
      const cursor = (first ?? history).next_cursor;
      if (!cursor || controller.signal.aborted) return;
      const next = await getAdminSandboxHistory(
        sandboxId,
        { limit: SANDBOX_EVENTS, cursor },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      if (next.next_cursor === cursor) throw new Error('Unable to load the complete history.');
      setHistory((current) => {
        if (!current) return { ...next, events: orderedEvents(next.events) };
        return {
          ...current,
          events: mergeEvents(current.events, next.events),
          next_cursor: next.next_cursor,
        };
      });
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (accessDenied(cause)) {
        setHistory(null);
        setDenied(true);
      } else {
        setMoreError(getErrorMessage(cause));
      }
    } finally {
      if (!controller.signal.aborted) setMoreLoading(false);
      if (moreRequest.current === controller) moreRequest.current = null;
    }
  }

  /** Reads again what a failure left from before, or did not bring at all. */
  function retry() {
    setLoadError(null);
    if (history) setChanges((value) => value + 1);
    else setRevision((value) => value + 1);
  }

  return {
    history,
    setHistory,
    loading,
    hasMore: Boolean(history?.next_cursor),
    moreLoading,
    setMoreLoading,
    moreError,
    deleting,
    setDeleting,
    loadError,
    /** Whether the events on screen are from before the read that failed. */
    stale: loadError !== null && outdated && history !== null,
    retry,
    setLoadError,
    setOutdated,
    actionError,
    setActionError,
    denied,
    setDenied,
    setRevision,
    moreRequest,
    actionRequest,
    loadMore,
  };
}

export type SandboxHistoryState = ReturnType<typeof useSandboxHistory>;
