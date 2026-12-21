import { useCallback, useEffect, useRef, useState } from 'react';
import { listAgentConversations, type AgentConversationApi } from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { onRetryReads, readAnswered, readFailed } from '@/lib/api/serverReach';
import { failureText } from '@/lib/utils/errors';
import { onAgentRecordsChanged } from '../agentPush';
import { toDisplayJob } from '../adapt/jobAdapter';
import type { ConversationRow } from './conversations';
import type { ConversationReader } from './sidebarReadQueue';

export interface SidebarConversation extends ConversationRow {
  archived: boolean;
  lastActivityAt: string | null;
  /**
   * Its title is still the one a Fork, an Edit & rewind or a side chat copied
   * from another conversation. Only a suffix sets that title apart, and a
   * narrow row cuts the suffix off, so the row marks the copy itself.
   */
  forked?: boolean;
}
export function conversationRow(row: AgentConversationApi): SidebarConversation {
  return {
    key: row.job.thread_id,
    job: { ...toDisplayJob(row.job), title: row.title },
    jobIds: [row.job.id],
    archived: row.archived,
    lastActivityAt: row.last_activity_at,
    forked: row.job.title_source === 'inherited',
  };
}
/** Whether a change gives a conversation a title other than a generated one. */
function renamed(change: { title?: string; titleSource?: 'generated' }): boolean {
  return change.title !== undefined && change.titleSource !== 'generated';
}
const EMPTY_ROWS: SidebarConversation[] = [];
const REORDER_PAGE = 50;

/**
 * The loaded list after one read of its first page, when only activity moved;
 * `null` when that read cannot say.
 *
 * Pinned rows come first, ordered by when they were pinned. Unpinned rows follow
 * by activity, which only moves forward, so an unpinned conversation that
 * changed since the list was read now sorts above every unpinned one that did
 * not. When the page's last row is an unpinned one that did not, every changed
 * row is on the page, and the loaded rows below that one are still exactly the
 * rows that follow it. A page that ends among pinned rows cannot say what
 * moved below it.
 */
export function reorderedRows(
  loaded: SidebarConversation[],
  page: SidebarConversation[],
  nextCursor: string | null,
): SidebarConversation[] | null {
  if (nextCursor === null) return page;
  const last = page[page.length - 1];
  const at = last && !last.job.pinnedAt ? loaded.findIndex((row) => row.key === last.key) : -1;
  if (at < 0) return null;
  const before = loaded[at];
  if (before.lastActivityAt !== last.lastActivityAt || before.job.pinnedAt !== last.job.pinnedAt)
    return null;
  const shown = new Set(page.map((row) => row.key));
  return [...page, ...loaded.slice(at + 1).filter((row) => !shown.has(row.key))];
}

type ConversationQuery = { q: string; repo?: string; includeArchived: boolean; pinned?: boolean };
type ReadRows = { rows: SidebarConversation[]; cursor: string | null };

/** The list after one read of its first page; `null` when it has to be read in full. */
async function readReordered(
  query: ConversationQuery,
  loaded: ReadRows,
  signal: AbortSignal,
  readPage: ConversationReader,
): Promise<ReadRows | null> {
  const result = await readPage({ ...query, cursor: undefined, limit: REORDER_PAGE }, signal);
  const page = result.conversations.map(conversationRow);
  const rows = reorderedRows(loaded.rows, page, result.next_cursor);
  return rows && { rows, cursor: result.next_cursor === null ? null : loaded.cursor };
}

/**
 * Every loaded row read again in batches, or the page after `next` merged
 * below them; `null` once `current` says the read no longer matters.
 */
async function readRows(
  query: ConversationQuery,
  next: string | undefined,
  loaded: SidebarConversation[],
  signal: AbortSignal,
  current: () => boolean,
  readPage: ConversationReader,
): Promise<ReadRows | null> {
  const targetCount = next ? 0 : loaded.length;
  const merged = new Map((next ? loaded : []).map((row) => [row.key, row]));
  let cursor = next;
  let following: string | null = null;
  do {
    // Each request recomputes conversation activity. Use the API's larger
    // batch size when refreshing history instead of repeating 50-row scans.
    const limit = next ? 50 : Math.min(200, Math.max(50, targetCount - merged.size));
    const result = await readPage({ ...query, cursor, limit }, signal);
    if (!current()) return null;
    result.conversations.map(conversationRow).forEach((row) => merged.set(row.key, row));
    following = result.next_cursor;
    cursor = following ?? undefined;
  } while (!next && following && merged.size < targetCount);
  return { rows: [...merged.values()], cursor: following };
}

/**
 * Refresh loaded rows in batches; polling must not discard earlier pages.
 *
 * `refresh` reads every loaded row again. `reorder` says only activity moved,
 * which can only lift rows to the top: it reads the first page and keeps the
 * rows below it when that page shows nothing else moved. The pinned list, and
 * a list whose last refresh failed, are read in full instead.
 *
 * A read the server did not answer shows no error: the list keeps its rows,
 * or says it is loading until it has some, and reads again when
 * `serverReach.ts` asks.
 */
export function useConversationList({
  q = '',
  repo,
  includeArchived = false,
  pinned,
  enabled = true,
  userId,
  refresh = 0,
  reorder = 0,
  refreshKey,
  retryKey,
  managedRefresh = false,
  readPage = listAgentConversations,
}: {
  q?: string;
  repo?: string;
  includeArchived?: boolean;
  pinned?: boolean;
  enabled?: boolean;
  userId?: string;
  refresh?: number;
  reorder?: number;
  refreshKey?: string;
  retryKey?: number;
  managedRefresh?: boolean;
  readPage?: ConversationReader;
} = {}) {
  const identity = JSON.stringify([q, repo, includeArchived, pinned, userId]);
  const [data, setData] = useState<{
    identity: string;
    rows: SidebarConversation[];
    cursor: string | null;
    loadedRefresh: number | null;
  }>({ identity, rows: [], cursor: null, loadedRefresh: null });
  const dataRef = useRef(data);
  dataRef.current = data;
  const [loadMode, setLoadMode] = useState<'foreground' | 'background' | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The last read went unanswered: until one is, the list is still loading.
  const [unanswered, setUnanswered] = useState(false);
  const generation = useRef(0);
  const failedRead = useRef(false);
  const activeRequest = useRef<AbortController | null>(null);
  // The read under way: one of the whole list, or of the page after its cursor.
  const busy = useRef<'all' | 'more' | null>(null);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => {
    generation.current += 1;
    activeRequest.current?.abort();
    setTick((v) => v + 1);
  }, []);
  useEffect(
    () =>
      onAgentSessionsChanged((change) => {
        setData((current) => ({
          ...current,
          rows: current.rows.flatMap((row) => {
            if (!change.threadIds.includes(row.key)) return [row];
            if (change.deleted || (change.archived && !includeArchived)) return [];
            return [
              {
                ...row,
                archived: change.archived ?? row.archived,
                // A title of the owner's own replaces the copied one, and with
                // it the mark; a generated title never replaces a copied one.
                forked: renamed(change) ? false : row.forked,
                job: {
                  ...row.job,
                  title: change.title ?? row.job.title,
                  pinnedAt:
                    change.pinnedAt !== undefined
                      ? (change.pinnedAt ?? undefined)
                      : row.job.pinnedAt,
                },
              },
            ];
          }),
        }));
        if (!managedRefresh) reload();
      }),
    [includeArchived, managedRefresh, reload],
  );
  // A pushed title or pin shows at once; the list owner's refresh then reads
  // the page again for order and activity.
  useEffect(
    () =>
      onAgentRecordsChanged((change) => {
        const threads = new Map(change.threads.map((thread) => [thread.id, thread]));
        if (threads.size === 0) return;
        setData((current) => ({
          ...current,
          rows: current.rows.map((row) => {
            const thread = threads.get(row.key);
            if (!thread || thread.deleted) return row;
            return {
              ...row,
              forked:
                thread.title_source !== undefined
                  ? thread.title_source === 'inherited'
                  : row.forked,
              job: {
                ...row.job,
                title: thread.title ?? row.job.title,
                pinnedAt:
                  thread.pinned_at !== undefined
                    ? (thread.pinned_at ?? undefined)
                    : row.job.pinnedAt,
              },
            };
          }),
        }));
      }),
    [],
  );
  const fetchPage = useCallback(
    async (next?: string, version = generation.current, mode: 'full' | 'reorder' = 'full') => {
      activeRequest.current?.abort();
      const controller = new AbortController();
      activeRequest.current = controller;
      busy.current = next ? 'more' : 'all';
      const previous = dataRef.current;
      // Refresh even an empty loaded list without inserting a status row and
      // shifting the sidebar. First loads and explicit pagination show progress.
      setLoadMode(
        !next && previous.identity === identity && previous.loadedRefresh !== null
          ? 'background'
          : 'foreground',
      );
      setError(null);
      failedRead.current = false;
      const query = { q, repo, includeArchived, pinned };
      const current = () => !controller.signal.aborted && generation.current === version;
      const answered = () => {
        setUnanswered(false);
        readAnswered();
      };
      try {
        if (mode === 'reorder') {
          const reordered = await readReordered(query, previous, controller.signal, readPage);
          if (!current()) return;
          if (reordered) {
            setData({ identity, ...reordered, loadedRefresh: previous.loadedRefresh });
            answered();
            return;
          }
        }
        const loaded = previous.identity === identity ? previous.rows : [];
        const read = await readRows(query, next, loaded, controller.signal, current, readPage);
        if (read) setData({ identity, ...read, loadedRefresh: refresh });
        answered();
      } catch (cause) {
        if (current()) {
          failedRead.current = true;
          const quiet = readFailed(cause);
          setUnanswered(quiet);
          if (!quiet) setError(failureText(cause, 'Could not load tasks'));
        }
      } finally {
        if (activeRequest.current === controller) activeRequest.current = null;
        if (generation.current === version) {
          busy.current = null;
          setLoadMode(null);
        }
      }
    },
    [q, repo, includeArchived, pinned, identity, refresh, readPage],
  );
  useEffect(() => {
    const version = ++generation.current;
    setError(null);
    busy.current = null;
    setLoadMode(null);
    if (enabled) void fetchPage(undefined, version);
    return () => {
      generation.current += 1;
      activeRequest.current?.abort();
      activeRequest.current = null;
    };
  }, [fetchPage, enabled, refresh, refreshKey, tick]);
  // A failed managed read must not wait for another token change. Each fresh
  // grouped snapshot retries only failed folders, never successful unchanged ones.
  const retryFailed = useCallback(() => {
    if (enabled && failedRead.current && !busy.current)
      void fetchPage(undefined, ++generation.current);
  }, [enabled, fetchPage]);
  useEffect(() => retryFailed(), [retryKey, retryFailed]);
  useEffect(() => onRetryReads(retryFailed), [retryFailed]);
  const appliedReorder = useRef(reorder);
  useEffect(() => {
    if (reorder === appliedReorder.current) return;
    appliedReorder.current = reorder;
    const loaded = dataRef.current;
    // The grouped token can arrive after an in-flight read took its snapshot.
    // Do not acknowledge that newer activity without actually reading it.
    if (enabled && managedRefresh && busy.current === 'all') {
      void fetchPage(undefined, ++generation.current);
      return;
    }
    // A read of the whole list under way, or none finished yet, already covers
    // the move. A page being loaded does not, so this read replaces it.
    if (
      !enabled ||
      busy.current === 'all' ||
      loaded.identity !== identity ||
      loaded.loadedRefresh === null
    )
      return;
    // Rows below the first page can be kept only from a read of this `refresh`.
    // Pinned rows keep their place as activity moves, so a page of the pinned
    // list never shows what moved below it.
    const mode =
      loaded.loadedRefresh === refresh && !pinned && !failedRead.current ? 'reorder' : 'full';
    void fetchPage(undefined, ++generation.current, mode);
  }, [reorder, enabled, identity, refresh, pinned, fetchPage, managedRefresh]);
  const rows = data.identity === identity ? data.rows : EMPTY_ROWS;
  const cursor = data.identity === identity ? data.cursor : null;
  const loadedRefresh = data.identity === identity ? data.loadedRefresh : null;
  const loadMore = useCallback(() => {
    if (enabled && cursor && !busy.current) void fetchPage(cursor);
  }, [cursor, enabled, fetchPage]);
  return {
    rows,
    cursor,
    loadedRefresh,
    loading: loadMode !== null,
    showLoading: loadMode === 'foreground' || (unanswered && loadedRefresh === null),
    error,
    loadMore,
    reload,
  };
}
