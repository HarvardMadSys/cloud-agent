import { useEffect, type Dispatch, type MutableRefObject, type SetStateAction } from 'react';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import { readConversationSelection } from '../conversation/threadHistory';
import type { SidebarPreferences } from './sidebarPreferences';
import { reconcileSidebarPins, type SidebarPinUpdate } from './SidebarRows';
import { conversationRow, type SidebarConversation } from './useConversationList';

/** The conversation read for a route, kept until the user or the route changes. */
export interface SelectedConversation {
  path: string;
  userId?: string;
  row: SidebarConversation;
  refresh: number;
}

/**
 * The open conversation: the one read for this route and user, with the pins
 * set since, or else a loaded row that holds the route's job.
 */
export function currentConversation({
  selected,
  pathname,
  userId,
  pinUpdates,
  pinnedList,
  list,
  knownRows,
}: {
  selected: SelectedConversation | null;
  pathname: string;
  userId: string | undefined;
  pinUpdates: ReadonlyMap<string, SidebarPinUpdate>;
  pinnedList: { rows: SidebarConversation[] };
  list: { rows: SidebarConversation[] };
  knownRows: Map<string, SidebarConversation>;
}): SidebarConversation | undefined {
  const selectedRow =
    selected?.path === pathname && selected.userId === userId
      ? reconcileSidebarPins([selected.row], pinUpdates, selected.refresh)[0]
      : undefined;
  const loadedCurrent =
    [...pinnedList.rows, ...list.rows].find((row) =>
      row.jobIds.some((id) => pathname === `/${id}`),
    ) ?? [...knownRows.values()].find((row) => row.jobIds.some((id) => pathname === `/${id}`));
  return selectedRow ?? loadedCurrent;
}

/**
 * Read the conversation a route opens, so the sidebar shows it and expands its
 * project before a list loads it. A read that a later route or a change to the
 * owner's conversations overtook is dropped, and the detail page reports a
 * failed one.
 */
export function useSelectedConversation({
  active,
  pathname,
  userId,
  reads,
  knownRows,
  refreshRef,
  sessionGeneration,
  sessionRefresh,
  setSelected,
  updatePreferences,
}: {
  active: boolean;
  pathname: string;
  userId: string | undefined;
  reads: AgentReadScope;
  knownRows: Map<string, SidebarConversation>;
  refreshRef: MutableRefObject<number>;
  sessionGeneration: MutableRefObject<number>;
  sessionRefresh: number;
  setSelected: Dispatch<SetStateAction<SelectedConversation | null>>;
  updatePreferences: (change: (old: SidebarPreferences) => SidebarPreferences) => void;
}) {
  useEffect(() => {
    let cancelled = false;
    const detailRefresh = refreshRef.current;
    const generation = sessionGeneration.current;
    if (!active) return;
    setSelected(null);
    const id = /^\/([^/]+)$/.exec(pathname)?.[1];
    if (
      !id ||
      ['archived', 'integrations', 'settings', 'connected', 'admin', 'login', 'setup'].includes(id)
    )
      return;
    readConversationSelection(reads, id)
      .then(({ job, thread, latest }) => {
        if (cancelled || generation !== sessionGeneration.current) return;
        const row = conversationRow({
          job: latest,
          title: thread?.title ?? job.title ?? job.task_prompt.split('\n')[0],
          archived: Boolean(thread?.archived_at),
          last_activity_at: thread?.updated_at ?? latest.created_at ?? null,
        });
        row.jobIds = [...new Set([id, ...(thread?.jobs.map((turn) => turn.id) ?? [])])];
        knownRows.set(row.key, row);
        setSelected({ path: pathname, userId, row, refresh: detailRefresh });
        updatePreferences((old) => ({
          ...old,
          expanded: { ...old.expanded, [row.job.repo]: true },
        }));
      })
      .catch(() => {
        /* Detail page owns errors; never guess a project. */
      });
    return () => {
      cancelled = true;
    };
  }, [
    active,
    pathname,
    userId,
    updatePreferences,
    knownRows,
    sessionRefresh,
    reads,
    refreshRef,
    sessionGeneration,
    setSelected,
  ]);
}
