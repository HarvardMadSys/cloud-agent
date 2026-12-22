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

/** A list's rows and the open conversation, which joins them while the list has not loaded it. */
function openRows(
  list: LoadedList,
  pinUpdates: ReadonlyMap<string, SidebarPinUpdate>,
  current: SidebarConversation | undefined,
  hiddenThreads: ReadonlySet<string>,
) {
  const rows = reconcileSidebarPins(list.rows, pinUpdates, list.loadedRefresh, true);
  if (current && !rows.some((row) => row.key === current.key)) rows.push(current);
  return rows.filter((row) => !row.archived && !hiddenThreads.has(row.key));
}

/** The flat list's rows, newest activity first. */
export function flatListRows(...list: Parameters<typeof openRows>) {
  return openRows(...list)
    .filter((row) => !row.job.pinnedAt)
    .sort(byRecentActivity);
}

/** The pinned section's rows, newest pin first. */
export function pinnedListRows(...list: Parameters<typeof openRows>) {
  return openRows(...list)
    .filter((row) => row.job.pinnedAt)
    .sort(byPinnedThenRecent);
}
