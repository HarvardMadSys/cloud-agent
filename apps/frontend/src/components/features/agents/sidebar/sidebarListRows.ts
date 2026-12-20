import { reconcileSidebarPins, type SidebarPinUpdate } from './SidebarRows';
import { byPinnedThenRecent, byRecentActivity } from './sidebarSort';
import type { SidebarConversation } from './useConversationList';

interface LoadedList {
  rows: SidebarConversation[];
  loadedRefresh: number | null;
}

/** Archived rows stay; the other rows archived or deleted since the list was read do not. */
export function visibleRows(rows: SidebarConversation[], hiddenThreads: ReadonlySet<string>) {
  return rows.filter((row) => row.archived || !hiddenThreads.has(row.key));
}

/**
 * The flat list's rows, newest activity first. The open conversation joins
 * them while the list has not loaded it.
 */
export function flatListRows(
  list: LoadedList,
  pinUpdates: ReadonlyMap<string, SidebarPinUpdate>,
  current: SidebarConversation | undefined,
  hiddenThreads: ReadonlySet<string>,
) {
  const flatSource = reconcileSidebarPins(list.rows, pinUpdates, list.loadedRefresh, true);
  if (current && !current.archived && !flatSource.some((row) => row.key === current.key))
    flatSource.push(current);
  return visibleRows(flatSource, hiddenThreads)
    .filter((row) => !row.job.pinnedAt && !row.archived)
    .sort(byRecentActivity);
}

/**
 * The pinned section's rows, newest pin first. The open conversation joins
 * them, when it is pinned, while the list has not loaded it.
 */
export function pinnedListRows(
  pinnedList: LoadedList,
  pinUpdates: ReadonlyMap<string, SidebarPinUpdate>,
  current: SidebarConversation | undefined,
  hiddenThreads: ReadonlySet<string>,
) {
  const pinnedSource = reconcileSidebarPins(
    pinnedList.rows,
    pinUpdates,
    pinnedList.loadedRefresh,
    true,
  );
  if (
    current?.job.pinnedAt &&
    !current.archived &&
    !pinnedSource.some((row) => row.key === current.key)
  )
    pinnedSource.push(current);
  return visibleRows(pinnedSource, hiddenThreads)
    .filter((row) => row.job.pinnedAt && !row.archived)
    .sort(byPinnedThenRecent);
}
