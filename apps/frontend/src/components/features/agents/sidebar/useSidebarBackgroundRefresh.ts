import { useCallback, useEffect, useRef, useState } from 'react';

import { useAgentPushLive } from '../pushedRecords';

/**
 * The sidebar's refreshes that nobody asked for: after a pushed change, on the
 * fallback poll, on moving to another page, and once a hidden page is visible
 * again.
 *
 * A hidden or inactive sidebar only notes that it owes a refresh, and pays it
 * in full once visible. `reorderInBackground` is for a change that only moved
 * activity, which can only lift rows to the top: `activityMoved` counts those,
 * and a list given it reads its first page instead of every loaded one.
 *
 * Moving to another page reads the lists again only while the owner's change
 * stream is down. While it flows, a shown sidebar hears every change to its
 * lists and a reconnect resyncs them, so a move only notes the new page.
 *
 * The settings pages hide the sidebar, and no push refreshes it there. The
 * lists catch up on their own, not through this hook: each one's `enabled`
 * follows `active`, and a list reads again whenever `enabled` turns true. So a
 * sidebar shown again reads them whether it comes back to the page it left,
 * the usual case, or to another.
 */
export function useSidebarBackgroundRefresh(
  active: boolean,
  reload: () => void,
  reloadProjects: () => void,
  pathname: string,
) {
  const backgroundRefreshPending = useRef(false);
  const refreshInBackground = useCallback(() => {
    if (!active || document.visibilityState === 'hidden') {
      backgroundRefreshPending.current = true;
      return;
    }
    backgroundRefreshPending.current = false;
    reload();
    reloadProjects();
  }, [active, reload, reloadProjects]);
  const [activityMoved, setActivityMoved] = useState(0);
  const reorderInBackground = useCallback(() => {
    if (!active || document.visibilityState === 'hidden') {
      backgroundRefreshPending.current = true;
      return;
    }
    setActivityMoved((value) => value + 1);
    reloadProjects();
  }, [active, reloadProjects]);

  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState !== 'hidden' && backgroundRefreshPending.current)
        refreshInBackground();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => document.removeEventListener('visibilitychange', onVisible);
  }, [refreshInBackground]);

  const pushLive = useAgentPushLive();
  const shownPath = useRef(pathname);
  useEffect(() => {
    if (!active || shownPath.current === pathname) return;
    shownPath.current = pathname;
    if (pushLive) return;
    reload();
    reloadProjects();
  }, [active, pathname, pushLive, reload, reloadProjects]);
  return { refreshInBackground, reorderInBackground, activityMoved };
}
