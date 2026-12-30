import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { readConversationSelection } from '@/components/features/agents/reading/threadHistory';
import type { SidebarPreferences } from './sidebarPreferences';
import { reconcileSidebarPins, type SidebarPinUpdate } from './SidebarRows';
import { conversationRow, type SidebarConversation } from './useConversationList';

const OTHER_PAGES = [
  'archived',
  'integrations',
  'settings',
  'usage',
  'connected',
  'admin',
  'login',
  'setup',
];
/** The turn whose page an address is; undefined for any other page. */
export function taskOfAddress(pathname: string): string | undefined {
  const id = /^\/([^/]+)$/.exec(pathname)?.[1];
  return id && !OTHER_PAGES.includes(id) ? id : undefined;
}

/** The conversation read for a route, kept until the user or the route changes. */
export interface SelectedConversation {
  path: string;
  userId?: string;
  row: SidebarConversation;
  refresh: number;
}

/**
 * The open conversation: the one read for this route and user, or else a loaded row that holds the
 * route's job.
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
  return (
    selectedRow ??
    [...pinnedList.rows, ...list.rows, ...knownRows.values()].find((row) =>
      row.jobIds.some((id) => pathname === `/${id}`),
    )
  );
}

/**
 * What the sidebar knows beside its lists: each row a list has shown, the conversation of the open
 * page, and the pins and archives made since the lists were read.
 */
export function useKnownConversations({
  active,
  pathname,
  userId,
  reads,
  lastRefresh,
  reload,
  updatePreferences,
}: {
  active: boolean;
  pathname: string;
  userId: string | undefined;
  reads: AgentReadScope;
  lastRefresh: () => number;
  reload: () => void;
  updatePreferences: (change: (old: SidebarPreferences) => SidebarPreferences) => void;
}) {
  const { knownRows, pinUpdates } = useMemo(
    () => ({
      userId,
      knownRows: new Map<string, SidebarConversation>(),
      pinUpdates: new Map<string, SidebarPinUpdate>(),
    }),
    [userId],
  );
  const [selected, setSelected] = useState<SelectedConversation | null>(null);
  const [hiddenThreads, setHiddenThreads] = useState<ReadonlySet<string>>(new Set());
  // Moves on with each announced change, which an older read of the open page does not have.
  const generation = useRef(0);
  const [readAgain, setReadAgain] = useState(0);
  useEffect(() => {
    setHiddenThreads(new Set());
  }, [userId]);
  useEffect(
    () =>
      onAgentSessionsChanged((change) => {
        generation.current += 1;
        setReadAgain(generation.current);
        for (const id of change.threadIds) {
          knownRows.delete(id);
          pinUpdates.delete(id);
        }
        reload();
        setHiddenThreads((current) => {
          const next = new Set(current);
          for (const id of change.threadIds) {
            if (change.archived === false && !change.deleted) next.delete(id);
            else if (change.archived || change.deleted) next.add(id);
          }
          return next;
        });
      }),
    [knownRows, pinUpdates, reload],
  );
  // Read the conversation a route opens, so the sidebar shows it and expands its project before a
  // list loads it. The detail page reports a failed read.
  useEffect(() => {
    let cancelled = false;
    const refresh = lastRefresh();
    const started = generation.current;
    if (!active) return;
    setSelected(null);
    const id = taskOfAddress(pathname);
    if (!id) return;
    readConversationSelection(reads, id)
      .then(({ job, thread, latest }) => {
        if (cancelled || started !== generation.current) return;
        const row = conversationRow({
          job: latest,
          title: thread?.title ?? job.title ?? job.task_prompt.split('\n')[0],
          archived: Boolean(thread?.archived_at),
          last_activity_at: thread?.updated_at ?? latest.created_at ?? null,
          forked_from_thread_id: thread?.forked_from?.thread_id,
        });
        row.jobIds = [...new Set([id, ...(thread?.jobs.map((turn) => turn.id) ?? [])])];
        knownRows.set(row.key, row);
        setSelected({ path: pathname, userId, row, refresh });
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
  }, [active, pathname, userId, updatePreferences, knownRows, readAgain, reads, lastRefresh]);

  /** Keeps the rows a list has read, and returns them as they are after a pin made here. */
  const remember = useCallback(
    (sourceRows: SidebarConversation[], loadedRefresh: number | null) => {
      const rows = reconcileSidebarPins(sourceRows, pinUpdates, loadedRefresh);
      if (!rows.length) return rows;
      rows.forEach((row) => {
        const previous = knownRows.get(row.key);
        knownRows.set(row.key, {
          ...row,
          jobIds: [...new Set([...(previous?.jobIds ?? []), ...row.jobIds])],
        });
      });
      setSelected((old) => {
        if (!old || loadedRefresh === null || loadedRefresh < old.refresh) return old;
        const row = rows.find((item) => item.key === old.row.key);
        if (!row) return old;
        return {
          ...old,
          row: { ...row, jobIds: [...new Set([...old.row.jobIds, ...row.jobIds])] },
          refresh: loadedRefresh,
        };
      });
      return rows;
    },
    [knownRows, pinUpdates],
  );
  /** Shows `row` where its pin puts it, until each list has made the reload numbered `refresh`. */
  const repin = (row: SidebarConversation, refresh: number) => {
    pinUpdates.set(row.key, { row, refresh });
    knownRows.set(row.key, row);
    setSelected((old) => (old?.row.key === row.key ? { ...old, row, refresh } : old));
  };
  /** Takes an archived or deleted conversation out of every list. */
  const hide = (key: string) => setHiddenThreads((old) => new Set(old).add(key));

  return { selected, knownRows, pinUpdates, hiddenThreads, remember, repin, hide };
}
