import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { onAgentRecordsChanged, PUSH_FALLBACK_POLL_MS, useAgentPushLive } from '../pushedRecords';
import { changesSidebarRows, SIDEBAR_ACTIVITY_REFRESH_MS } from './sidebarRecordChanges';
import { useSidebarBackgroundRefresh } from './useSidebarBackgroundRefresh';

/** A hidden tab sends no read, and only notes that it owes one, so there is nothing to wait for. */
const inView = () => document.visibilityState !== 'hidden';

/**
 * When the sidebar's lists read again. `refresh` counts full reloads and
 * `activityMoved` counts changes that only moved activity (see
 * `useSidebarBackgroundRefresh`).
 *
 * A pushed change that adds, removes or alters a row reloads at once; one that
 * only moved activity reorders at most once per `SIDEBAR_ACTIVITY_REFRESH_MS`.
 * While a project has running tasks, a poll refreshes too, slower while the
 * push stream is live. Neither the poll nor the read for activity is sent while
 * `awaited` says that another is still out, whose answer it would drop: the poll
 * passes its turn, and activity waits for another window.
 */
export function useSidebarRefresh({
  active,
  userId,
  pathname,
  hasActiveProjects,
  reloadProjects,
  awaited,
}: {
  active: boolean;
  userId: string | undefined;
  pathname: string;
  hasActiveProjects: boolean;
  reloadProjects: () => void;
  awaited: () => boolean;
}) {
  const [refresh, setRefresh] = useState(0);
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;
  /** Gives the number of the reload it asks for, as `lastRefresh` does for the newest. */
  const reload = useCallback(() => {
    refreshRef.current += 1;
    setRefresh(refreshRef.current);
    return refreshRef.current;
  }, []);
  const lastRefresh = useCallback(() => refreshRef.current, []);
  const { refreshInBackground, reorderInBackground, activityMoved } = useSidebarBackgroundRefresh(
    active,
    reload,
    reloadProjects,
    pathname,
  );
  const pushedRecords = useMemo(
    () => ({ userId, shown: new Map<string, string>() }),
    [userId],
  ).shown;

  const activityRefresh = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    if (!active) return;
    // Only activity moved, which can only reorder rows: read it at most once per window.
    const reorderLater = () => {
      activityRefresh.current = setTimeout(() => {
        activityRefresh.current = null;
        if (inView() && awaited()) reorderLater();
        else reorderInBackground();
      }, SIDEBAR_ACTIVITY_REFRESH_MS);
    };
    const unsubscribe = onAgentRecordsChanged((change) => {
      // Usage and queue hints belong to detail panes.
      if (!change.resync && change.jobs.length === 0 && change.threads.length === 0) return;
      if (changesSidebarRows(change, pushedRecords)) {
        if (activityRefresh.current) clearTimeout(activityRefresh.current);
        activityRefresh.current = null;
        refreshInBackground();
        return;
      }
      if (!activityRefresh.current) reorderLater();
    });
    return () => {
      unsubscribe();
      if (activityRefresh.current) clearTimeout(activityRefresh.current);
      activityRefresh.current = null;
    };
  }, [active, pushedRecords, refreshInBackground, reorderInBackground, awaited]);

  const pushLive = useAgentPushLive();
  useEffect(() => {
    if (!active || !hasActiveProjects) return;
    const poll = () => {
      if (!inView() || !awaited()) refreshInBackground();
    };
    const timer = setInterval(poll, pushLive ? PUSH_FALLBACK_POLL_MS : 10000);
    return () => clearInterval(timer);
  }, [active, hasActiveProjects, pushLive, refreshInBackground, awaited]);

  return { refresh, lastRefresh, reload, activityMoved };
}
