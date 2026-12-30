import { useCallback, useEffect, useRef, useState } from 'react';
import { listAgentConversations, type AgentConversationApi } from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { onRetryReads, readAnswered, readFailed } from '@/lib/api/serverReach';
import { failureText } from '@/lib/utils/errors';
import { onAgentRecordsChanged } from '../pushedRecords';
import { recordedJob } from '../adapt/recordedJob';
import type { AgentJob } from '../types';
import type { ConversationReader } from './sidebarReadQueue';

export interface SidebarConversation {
  key: string;
  job: AgentJob;
  jobIds: string[];
  archived: boolean;
  lastActivityAt: string | null;
  /**
   * It is a copy of another conversation: the service names that one, or the title is still the one
   * a Fork, an Edit & rewind or a side chat copied.
   */
  forked?: boolean;
  /** The conversation it was copied from, while the owner still has that one. */
  forkedFrom?: string;
}
export function conversationRow(row: AgentConversationApi): SidebarConversation {
  return {
    key: row.job.thread_id,
    job: { ...recordedJob(row.job), title: row.title },
    jobIds: [row.job.id],
    archived: row.archived,
    lastActivityAt: row.last_activity_at ?? null,
    forked: isCopy(row.job.title_source, row.forked_from_thread_id),
    forkedFrom: row.forked_from_thread_id ?? undefined,
  };
}
function isCopy(titleSource: string | null | undefined, source: string | null | undefined) {
  return Boolean(source) || titleSource === 'inherited';
}
/** Whether a change gives a conversation a title other than a generated one. */
function renamed(change: { title?: string; titleSource?: 'generated' }): boolean {
  return change.title !== undefined && change.titleSource !== 'generated';
}
interface RowPatch {
  archived?: boolean;
  forked?: boolean;
  title?: string;
  /** `null` unpins; left out, the pin stays. */
  pinnedAt?: string | null;
}
/** The row with the patch in it, or the row itself when that changes nothing. */
function patchedRow(row: SidebarConversation, patch: RowPatch): SidebarConversation {
  const archived = patch.archived ?? row.archived;
  const forked = patch.forked ?? row.forked;
  const title = patch.title ?? row.job.title;
  const pinnedAt = patch.pinnedAt === undefined ? row.job.pinnedAt : (patch.pinnedAt ?? undefined);
  if (
    archived === row.archived &&
    forked === row.forked &&
    title === row.job.title &&
    pinnedAt === row.job.pinnedAt
  )
    return row;
  return { ...row, archived, forked, job: { ...row.job, title, pinnedAt } };
}
/**
 * The list with `patch` applied to each row, where `null` drops one. It is the same object when no
 * row changed, so that nothing is drawn again.
 */
function patchedList<T extends { rows: SidebarConversation[] }>(
  list: T,
  patch: (row: SidebarConversation) => SidebarConversation | null,
): T {
  const rows = list.rows.flatMap((row) => patch(row) ?? []);
  const same = rows.length === list.rows.length && rows.every((row, at) => row === list.rows[at]);
  return same ? list : { ...list, rows };
}
const EMPTY_ROWS: SidebarConversation[] = [];
const REORDER_PAGE = 50;
/** How many rows "show more" reads. */
const MORE_ROWS = 50;

/**
 * The loaded list after one read of its first page, when only activity moved; `null` when that read
 * cannot say. Pinned rows come first, then unpinned ones by activity, which only moves forward:
 * when the page's last row is an unpinned one that did not change, every changed row is on the
 * page, and the loaded rows below it still follow. A page that ends among pinned rows cannot say.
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
 * The first `count` rows read again in batches, or the page after `next` merged below the loaded
 * ones; `null` once `current` says the read no longer matters.
 */
async function readRows(
  query: ConversationQuery,
  next: string | undefined,
  loaded: SidebarConversation[],
  count: number,
  signal: AbortSignal,
  current: () => boolean,
  readPage: ConversationReader,
): Promise<ReadRows | null> {
  const merged = new Map((next ? loaded : []).map((row) => [row.key, row]));
  let cursor = next;
  let following: string | null = null;
  do {
    // Each request recomputes conversation activity, so refresh history in the API's larger
    // batches.
    const limit = next ? MORE_ROWS : Math.min(200, Math.max(MORE_ROWS, count - merged.size));
    const result = await readPage({ ...query, cursor, limit }, signal);
    if (!current()) return null;
    result.conversations.map(conversationRow).forEach((row) => merged.set(row.key, row));
    following = result.next_cursor;
    cursor = following ?? undefined;
  } while (!next && following && merged.size < count);
  return { rows: [...merged.values()], cursor: following };
}

/**
 * A paged list of conversations. `refresh` reads every loaded row again. `reorder` says only
 * activity moved, which can only lift rows to the top: it reads the first page and keeps the rows
 * below it when that page shows nothing else moved. A read the server did not answer shows no
 * error, and reads again when `serverReach.ts` asks.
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
}) {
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
  // How many rows a "show more" that the server has not answered yet is to add: a read that takes
  // its place reads them too.
  const wanted = useRef(0);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => {
    generation.current += 1;
    activeRequest.current?.abort();
    setTick((v) => v + 1);
  }, []);
  useEffect(
    () =>
      onAgentSessionsChanged((change) => {
        setData((current) =>
          patchedList(current, (row) => {
            if (!change.threadIds.includes(row.key)) return row;
            if (change.deleted || (change.archived && !includeArchived)) return null;
            return patchedRow(row, {
              archived: change.archived,
              // An owner's own title replaces the copied one, which is all that marks a copy
              // whose source is gone.
              forked: renamed(change) ? isCopy(null, row.forkedFrom) : undefined,
              title: change.title,
              pinnedAt: change.pinnedAt,
            });
          }),
        );
        if (!managedRefresh) reload();
      }),
    [includeArchived, managedRefresh, reload],
  );
  // A pushed title or pin shows at once; the list owner's refresh then reads the page again.
  useEffect(
    () =>
      onAgentRecordsChanged((change) => {
        const threads = new Map(change.threads.map((thread) => [thread.id, thread]));
        if (threads.size === 0) return;
        setData((current) =>
          patchedList(current, (row) => {
            const thread = threads.get(row.key);
            if (!thread || thread.deleted) return row;
            return patchedRow(row, {
              forked:
                thread.title_source !== undefined
                  ? isCopy(thread.title_source, row.forkedFrom)
                  : undefined,
              title: thread.title ?? undefined,
              pinnedAt: thread.pinned_at,
            });
          }),
        );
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
      // Refresh even an empty loaded list without inserting a status row and shifting the sidebar.
      setLoadMode(
        !wanted.current && previous.identity === identity && previous.loadedRefresh !== null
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
        const read = await readRows(
          query,
          next,
          loaded,
          loaded.length + wanted.current,
          controller.signal,
          current,
          readPage,
        );
        if (read) {
          wanted.current = 0;
          setData({ identity, ...read, loadedRefresh: refresh });
        }
        answered();
      } catch (cause) {
        if (current()) {
          failedRead.current = true;
          const quiet = readFailed(cause);
          setUnanswered(quiet);
          if (!quiet) {
            wanted.current = 0;
            setError(failureText(cause, 'Could not load tasks'));
          }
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
  // A failed managed read must not wait for another token change: each fresh grouped snapshot
  // retries only failed folders.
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
    // The grouped token can arrive after an in-flight read took its snapshot. Do not acknowledge
    // that newer activity without actually reading it.
    if (enabled && managedRefresh && busy.current === 'all') {
      void fetchPage(undefined, ++generation.current);
      return;
    }
    // A read of the whole list under way, or none finished yet, already covers the move. A page
    // being loaded does not, so this read replaces it.
    if (
      !enabled ||
      busy.current === 'all' ||
      loaded.identity !== identity ||
      loaded.loadedRefresh === null
    )
      return;
    // Rows below the first page can be kept only from a read of this `refresh`. A page of the
    // pinned list never shows what moved below it, and one does not bring what "show more" wants.
    const mode =
      loaded.loadedRefresh === refresh && !pinned && !failedRead.current && !wanted.current
        ? 'reorder'
        : 'full';
    void fetchPage(undefined, ++generation.current, mode);
  }, [reorder, enabled, identity, refresh, pinned, fetchPage, managedRefresh]);
  const rows = data.identity === identity ? data.rows : EMPTY_ROWS;
  const cursor = data.identity === identity ? data.cursor : null;
  const loadedRefresh = data.identity === identity ? data.loadedRefresh : null;
  const loadMore = useCallback(() => {
    if (!enabled || !cursor || busy.current) return;
    wanted.current = MORE_ROWS;
    void fetchPage(cursor);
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
