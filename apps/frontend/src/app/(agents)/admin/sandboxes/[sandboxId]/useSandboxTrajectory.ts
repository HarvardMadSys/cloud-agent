import { useEffect, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { getAdminSandboxTrajectory, type AdminSandboxTrajectory } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';

import { SANDBOX_EVENTS, sandboxTrajectory } from '../../reads/sandboxes';
import { accessDenied } from '../../shared';

import { mergeEvents, orderedEvents } from './trajectoryEvents';

/**
 * The detail page's state for one sandbox. It opens with the first page of the
 * trajectory kept from the last visit, reads that page on mount and after each
 * `setRevision`, reads the next page on `loadMore`, and aborts both the
 * next-page read and the deletion request when the page unmounts. The deletion
 * request's own state is declared here, among the rest, in the order the page
 * has always declared it.
 */
export function useSandboxTrajectory(sandboxId: string) {
  const account = useSignedInAccount();
  const [trajectory, setTrajectory] = useState<AdminSandboxTrajectory | null>(() =>
    sandboxTrajectory.last(account, sandboxId),
  );
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const [revision, setRevision] = useState(0);
  const moreRequest = useRef<AbortController | null>(null);
  /** The read of the first page under way. */
  const firstRead = useRef<Promise<AdminSandboxTrajectory | null> | null>(null);
  const actionRequest = useRef<AbortController | null>(null);

  useEffect(() => {
    let left = false;
    const again = revision > 0;
    moreRequest.current?.abort();
    moreRequest.current = null;
    setLoadingMore(false);
    if (again) setTrajectory(null);
    setLoading(true);
    setLoadError(null);
    const read = again
      ? sandboxTrajectory.reread(account, sandboxId)
      : sandboxTrajectory.read(account, sandboxId);
    firstRead.current = read
      .then((next) => {
        if (left) return null;
        setTrajectory(next);
        return next;
      })
      .catch((cause: unknown) => {
        if (left) return null;
        if (accessDenied(cause)) {
          setTrajectory(null);
          setDenied(true);
        } else {
          setLoadError(getErrorMessage(cause));
        }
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
  }, [account, revision, sandboxId]);

  useEffect(
    () => () => {
      moreRequest.current?.abort();
      actionRequest.current?.abort();
    },
    [],
  );

  async function loadMore() {
    if (!trajectory?.next_cursor || moreRequest.current) return;
    const controller = new AbortController();
    moreRequest.current = controller;
    setLoadingMore(true);
    setLoadError(null);
    try {
      // What follows a kept first page would be lost with it once that is read again.
      const first = firstRead.current ? await firstRead.current : null;
      const cursor = (first ?? trajectory).next_cursor;
      if (!cursor || controller.signal.aborted) return;
      const next = await getAdminSandboxTrajectory(
        sandboxId,
        { limit: SANDBOX_EVENTS, cursor },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      if (next.next_cursor === cursor) throw new Error('Unable to load the complete trajectory.');
      setTrajectory((current) => {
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
        setTrajectory(null);
        setDenied(true);
      } else {
        setLoadError(getErrorMessage(cause));
      }
    } finally {
      if (!controller.signal.aborted) setLoadingMore(false);
      if (moreRequest.current === controller) moreRequest.current = null;
    }
  }

  return {
    trajectory,
    setTrajectory,
    loading,
    loadingMore,
    setLoadingMore,
    deleting,
    setDeleting,
    loadError,
    setLoadError,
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

export type SandboxTrajectoryState = ReturnType<typeof useSandboxTrajectory>;
