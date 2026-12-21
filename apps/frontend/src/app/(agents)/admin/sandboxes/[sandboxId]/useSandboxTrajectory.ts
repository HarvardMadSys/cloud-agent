import { useEffect, useRef, useState } from 'react';

import { getAdminSandboxTrajectory, type AdminSandboxTrajectory } from '@/lib/api/adminSandboxes';
import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied } from '../../shared';

import { mergeEvents, orderedEvents } from './trajectoryEvents';

export const PAGE_SIZE = 200;

/**
 * The detail page's state for one sandbox. It reads the first page of the
 * trajectory on mount and after each `setRevision`, reads the next page on
 * `loadMore`, and aborts both the next-page read and the deletion request when
 * the page unmounts. The deletion request's own state is declared here, among
 * the rest, in the order the page has always declared it.
 */
export function useSandboxTrajectory(sandboxId: string) {
  const [trajectory, setTrajectory] = useState<AdminSandboxTrajectory | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const [revision, setRevision] = useState(0);
  const moreRequest = useRef<AbortController | null>(null);
  const actionRequest = useRef<AbortController | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    moreRequest.current?.abort();
    moreRequest.current = null;
    setLoadingMore(false);
    setTrajectory(null);
    setLoading(true);
    setLoadError(null);
    getAdminSandboxTrajectory(sandboxId, { limit: PAGE_SIZE }, controller.signal)
      .then((next) => {
        if (controller.signal.aborted) return;
        setTrajectory({ ...next, events: orderedEvents(next.events) });
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        if (accessDenied(cause)) {
          setTrajectory(null);
          setDenied(true);
        } else {
          setLoadError(getErrorMessage(cause));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [revision, sandboxId]);

  useEffect(
    () => () => {
      moreRequest.current?.abort();
      actionRequest.current?.abort();
    },
    [],
  );

  async function loadMore() {
    const cursor = trajectory?.next_cursor;
    if (!cursor || moreRequest.current) return;
    const controller = new AbortController();
    moreRequest.current = controller;
    setLoadingMore(true);
    setLoadError(null);
    try {
      const next = await getAdminSandboxTrajectory(
        sandboxId,
        { limit: PAGE_SIZE, cursor },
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
