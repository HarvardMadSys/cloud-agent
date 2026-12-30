'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocale } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import {
  AGENT_SESSION_SELECTION_LIMIT as BULK_LIMIT,
  deleteAgentSessions,
  listAgentSessions,
  setAgentSessionsArchived,
  type AgentSessionApi,
  type AgentSessionListOptions,
} from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import type { TranslationKey } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { FLIP_KEY, useFlipRows } from '@/lib/useFlipRows';
import { useRefocus } from '@/lib/useRefocus';
import { useSearchText } from '@/lib/useSearchText';
import { useSkeleton } from '@/lib/useSkeleton';
import { projectKey } from '@/lib/temporaryWorkspace';
import { APIError, failureText } from '@/lib/utils/errors';
import { pollWhileVisible } from '@/lib/visiblePolling';
import { ArchiveDeleteDialog, SESSION_ERROR_KEYS, scratchJobIds } from './ArchiveControls';
import { ArchiveAutoLoad } from './ArchiveAutoLoad';
import { ArchiveEmpty, ArchiveLoadFailed, ArchiveNotice, type Notice } from './ArchiveMessages';
import { ArchiveFilters, ArchivePage } from './ArchivePage';
import { ArchiveProjectSection, type ArchiveProject } from './ArchiveProjectSection';
import { awaitsArchive, startArchiveRead, type ArchiveReads } from './archiveReads';
import { ARCHIVE_LOAD, ArchiveListSkeleton } from './ArchiveSkeleton';
import { projectTitle } from './conversations';
import type { ConversationState } from '../types';
import { ErrorText } from '@/components/ui/ErrorText';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { TrashIcon } from '@/components/ui/icons';

const GROUPS_PER_PAGE = 6;
const BULK_PAGE_SIZE = 100;

interface DeleteSnapshot {
  sessions: AgentSessionApi[];
  skipped: number;
  scope: string;
}

/** What to say when an action fails with no reason of its own; any other key is an unarchive. */
const ACTION_FAILED: Record<string, TranslationKey> = {
  'prepare-delete': 'archive.prepareFailed',
  delete: 'archive.deleteFailed',
  undo: 'archive.undoFailed',
};

/** The tasks chosen are not as the list shows them any more. */
const isStaleSelection = (cause: unknown) =>
  cause instanceof APIError && [404, 409].includes(cause.statusCode ?? 0);

const isFiltered = ({ search, repo, state }: AgentSessionListOptions) =>
  Boolean(search || repo || state);

export function ArchivedTasksView() {
  const { t } = useLocale();
  const [query, setQuery] = useState('');
  const [search, setSearch] = useSearchText(query, setQuery);
  const [repo, setRepo] = useState('');
  const [state, setState] = useState<ConversationState | ''>('');
  const [projects, setProjects] = useState<ArchiveProject[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(false);
  const [revision, setRevision] = useState(0);
  const [shownGroups, setShownGroups] = useState(GROUPS_PER_PAGE);
  const [shownCounts, setShownCounts] = useState<Record<string, number>>({});
  const [liveGroups, setLiveGroups] = useState<Record<string, boolean>>({});
  const [removed, setRemoved] = useState<Set<string>>(new Set());
  const [notice, setNotice] = useState<Notice | null>(null);
  const [pendingDelete, setPendingDelete] = useState<DeleteSnapshot | null>(null);
  const actionRequest = useRef<AbortController | null>(null);
  const loadedFilters = useRef<AgentSessionListOptions | null>(null);
  const [reads] = useState<ArchiveReads>(() => new Set());
  const {
    busy,
    error: actionError,
    run,
    clear,
  } = useAction<string>((cause, key) => {
    const message = actionFailure(
      cause,
      t(ACTION_FAILED[key as string] ?? 'archive.unarchiveFailed'),
    );
    return key === 'delete' && isStaleSelection(cause)
      ? `${message} ${t('archive.selectionChanged')}`
      : message;
  });

  useEffect(
    () =>
      onAgentSessionsChanged((change) => {
        setRemoved((current) => {
          const next = new Set(current);
          for (const id of change.threadIds) {
            if (change.deleted || change.archived === false) next.add(id);
            else if (change.archived === true) next.delete(id);
          }
          return next;
        });
        setRevision((current) => current + 1);
      }),
    [],
  );

  useEffect(() => () => actionRequest.current?.abort(), []);

  const filters = useMemo<AgentSessionListOptions>(
    () => ({
      archived: true,
      ...(query ? { search: query } : {}),
      ...(repo ? { repo } : {}),
      ...(state ? { state } : {}),
    }),
    [query, repo, state],
  );

  const hasLiveSessions = Object.values(liveGroups).some(Boolean);
  useEffect(() => {
    if (!hasLiveSessions || busy || pendingDelete) return;
    return pollWhileVisible(async () => {
      if (!awaitsArchive(reads)) setRevision((current) => current + 1);
      return 10_000;
    }, 10_000);
  }, [hasLiveSessions, busy, pendingDelete, reads]);

  useEffect(() => {
    const controller = startArchiveRead(reads);
    if (loadedFilters.current !== filters) setLoading(true);
    setRefreshing(true);
    setError(false);
    // Facets cover all matching history. Each project pages its own rows, so one large repository
    // cannot push every smaller project off the page.
    void listAgentSessions({ ...filters, limit: 1 }, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        if (result.projects === null || result.total === null)
          throw new Error('Archive summary is missing');
        // Keyed like the sidebar, so the temporary workspaces are one project.
        setProjects(
          result.projects.map((project) => ({
            ...project,
            repo: projectKey(project.repo, project.project_id),
          })),
        );
        setTotal(result.total);
        if (loadedFilters.current !== filters) {
          setShownGroups(GROUPS_PER_PAGE);
          setShownCounts({});
          setLiveGroups({});
        }
        loadedFilters.current = filters;
        setLoading(false);
        setRefreshing(false);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setError(true);
        setLoading(false);
        setRefreshing(false);
      })
      .finally(() => reads.delete(controller));
    return () => controller.abort();
  }, [filters, revision, reads]);

  const filtered = isFiltered(filters);
  const hasCurrentIndex = loadedFilters.current === filters;
  const filterPending = search.trim() !== query;
  // Nothing is sent about a list that is being read or changed. Its buttons only wait: a refresh
  // comes every few seconds while a task here is live, and would take the focus from them.
  const held = busy !== false || refreshing || filterPending || loading;
  const outline = useSkeleton(loading, ARCHIVE_LOAD);
  // The list last read stays, under its own filters, until the next one's
  // outline is due: most answers come before that, and then nothing blinks.
  const listFilters = (!hasCurrentIndex && loadedFilters.current) || filters;
  const listShown = !loading || (outline.phase === 'waiting' && loadedFilters.current !== null);
  // An outline that was shown is not swapped for the empty message in a flash.
  const outlined = !listShown || (total === 0 && outline.phase === 'shown');
  const page = useRef<HTMLElement>(null);
  const refocus = useRefocus(page);
  useFlipRows(page, outline.phase === 'gone');
  const matchingProjects = projects.filter(
    (project) => !listFilters.repo || project.repo === listFilters.repo,
  );
  const displayedProjects = matchingProjects.slice(0, shownGroups);
  const showNextProjects = useCallback(() => {
    setShownGroups((count) => count + GROUPS_PER_PAGE);
  }, []);
  const shownTotal = displayedProjects.reduce(
    (sum, project) => sum + (shownCounts[project.repo] ?? 0),
    0,
  );
  const setShownCount = useCallback((project: string, count: number) => {
    setShownCounts((current) =>
      current[project] === count ? current : { ...current, [project]: count },
    );
  }, []);
  const setNeedsRefresh = useCallback((project: string, value: boolean) => {
    setLiveGroups((current) =>
      current[project] === value ? current : { ...current, [project]: value },
    );
  }, []);
  function clearFilters() {
    setSearch('');
    setRepo('');
    setState('');
  }

  function actionFailure(cause: unknown, fallback: string): string {
    if (!(cause instanceof APIError)) return fallback;
    if (cause.code === 'session_selection_too_large')
      return t('archive.bulkLimit', { count: BULK_LIMIT });
    // Own entries only: a code of `__proto__` must not find Object.prototype's.
    const key = Object.hasOwn(SESSION_ERROR_KEYS, cause.code)
      ? SESSION_ERROR_KEYS[cause.code as keyof typeof SESSION_ERROR_KEYS]
      : undefined;
    return key ? t(key) : failureText(cause, fallback);
  }

  async function collectSessions(project?: string): Promise<AgentSessionApi[]> {
    const tooLarge = () =>
      new APIError('session_selection_too_large', 'Selection exceeds the bulk limit');
    actionRequest.current?.abort();
    const controller = new AbortController();
    actionRequest.current = controller;
    const byId = new Map<string, AgentSessionApi>();
    const cursors = new Set<string>();
    let cursor: string | undefined;
    let pages = 0;
    do {
      // Bound requests too: concurrent changes must not keep collection paging forever.
      if (++pages > Math.ceil(BULK_LIMIT / BULK_PAGE_SIZE) + 1) throw tooLarge();
      const page = await listAgentSessions(
        {
          ...filters,
          ...(project !== undefined ? { repo: project } : {}),
          limit: BULK_PAGE_SIZE,
          includeSummary: !cursor,
          ...(cursor ? { cursor } : {}),
        },
        controller.signal,
      );
      if (!cursor && page.total === null) throw new Error('Archive summary is missing');
      if (page.total !== null && page.total > BULK_LIMIT) throw tooLarge();
      for (const session of page.sessions) byId.set(session.thread_id, session);
      if (byId.size > BULK_LIMIT) throw tooLarge();
      const next = page.next_cursor;
      if (next && cursors.has(next)) throw new Error('Repeated archive cursor');
      if (next) cursors.add(next);
      cursor = next ?? undefined;
    } while (cursor);
    return [...byId.values()];
  }

  /** One action at a time. A selection that has changed since is read again. */
  function act(key: string, action: () => Promise<void>) {
    void run(async () => {
      try {
        await action();
      } catch (cause) {
        if (isStaleSelection(cause)) {
          setPendingDelete(null);
          setRevision((current) => current + 1);
        }
        throw cause;
      }
    }, key);
  }

  /** Where focus goes once a task has left: the next one, the one before, or the notice. */
  function rowsBeside(threadId?: string): string[] {
    const rows = [
      ...(page.current?.querySelectorAll<HTMLElement>('[data-focus^="unarchive:"]') ?? []),
    ].map((control) => control.dataset.focus ?? '');
    const at = rows.indexOf(`unarchive:${threadId}`);
    return [...rows.slice(at + 1), ...rows.slice(0, Math.max(at, 0)).reverse(), 'undo', 'dismiss'];
  }

  function unarchive(session?: AgentSessionApi, project?: string) {
    const beside = rowsBeside(session?.thread_id);
    act(session?.thread_id ?? project ?? 'unarchive', async () => {
      const sessions = session ? [session] : await collectSessions(project);
      if (!sessions.length) return;
      const result = await setAgentSessionsArchived(
        sessions.map((item) => item.thread_id),
        false,
      );
      const ids = result.sessions.map((item) => item.thread_id);
      const restored = sessions.filter((item) => ids.includes(item.thread_id));
      setRemoved((current) => new Set([...current, ...ids]));
      setNotice({
        kind: 'unarchived',
        ids,
        href: restored.length === 1 ? `/${restored[0].job.id}` : '/',
      });
      refocus(beside);
    });
  }

  function prepareDelete(session?: AgentSessionApi, project?: string) {
    const projectName =
      project !== undefined ? projects.find((item) => item.repo === project)?.project_name : null;
    const title = project !== undefined ? projectTitle(project, t, projectName) : '';
    const scope = session
      ? t('archive.scopeSession', { title: session.title })
      : project !== undefined
        ? t(filtered ? 'archive.scopeProjectFiltered' : 'archive.scopeProject', { project: title })
        : t(filtered ? 'archive.scopeFiltered' : 'archive.scopeAll');
    act('prepare-delete', async () => {
      const sessions = session ? [session] : await collectSessions(project);
      const deletable = sessions.filter((item) => item.can_delete);
      setPendingDelete({ sessions: deletable, skipped: sessions.length - deletable.length, scope });
    });
  }

  function confirmDelete(sessions: AgentSessionApi[]) {
    const beside = rowsBeside(sessions[0]?.thread_id);
    act('delete', async () => {
      const result = await deleteAgentSessions(sessions.map((session) => session.thread_id));
      setRemoved((current) => new Set([...current, ...result.thread_ids]));
      setNotice({ kind: 'deleted', count: result.thread_ids.length });
      setPendingDelete(null);
      refocus(beside);
    });
  }

  function undo() {
    if (notice?.kind !== 'unarchived') return;
    const { ids } = notice;
    act('undo', async () => {
      const result = await setAgentSessionsArchived(ids, true).catch((cause: unknown) => {
        if (cause instanceof APIError && cause.statusCode === 404) setNotice(null);
        throw cause;
      });
      setRemoved((current) => {
        const next = new Set(current);
        for (const session of result.sessions) next.delete(session.thread_id);
        return next;
      });
      setNotice({ kind: 'undone' });
      refocus('dismiss');
    });
  }

  return (
    <ArchivePage
      ref={page}
      action={
        // A new filter keeps the last count until its own read answers, so the button waits
        // disabled rather than flickering out and back.
        total > 0 ? (
          <Button
            size="sm"
            disabled={error}
            held={held}
            onClick={() => prepareDelete()}
            className="ml-auto text-status-error"
          >
            <TrashIcon />
            {t(filtered ? 'archive.deleteFiltered' : 'archive.deleteAll')}
          </Button>
        ) : null
      }
    >
      {notice ? (
        <ArchiveNotice
          notice={notice}
          held={busy !== false || refreshing}
          onUndo={undo}
          onDismiss={() => {
            setNotice(null);
            refocus(rowsBeside());
          }}
        />
      ) : null}
      {actionError && !pendingDelete ? (
        <ErrorText role="alert" className="mt-4 text-xs">
          {actionError}
        </ErrorText>
      ) : null}
      {error && hasCurrentIndex ? (
        <RetryNotice
          className="mt-4 text-xs"
          message={t('archive.refreshFailed')}
          onRetry={() => setRevision((current) => current + 1)}
        />
      ) : null}
      {busy === 'prepare-delete' ? (
        <p role="status" className="mt-4 text-xs text-secondary">
          {t('archive.preparing')}
        </p>
      ) : null}

      <ArchiveFilters
        search={search}
        state={state}
        repo={repo}
        repos={projects.map((project) => project.repo)}
        disabled={busy !== false}
        onSearch={setSearch}
        onState={setState}
        onRepo={setRepo}
      />

      {loading ? (
        <p role="status" className="sr-only">
          {t('archive.loading')}
        </p>
      ) : null}
      {outlined ? (
        <ArchiveListSkeleton phase={outline.phase} carried={outline.carried} />
      ) : error && !loading && !hasCurrentIndex ? (
        <ArchiveLoadFailed onRetry={() => setRevision((current) => current + 1)} />
      ) : total === 0 ? (
        <ArchiveEmpty filtered={isFiltered(listFilters)} onClear={clearFilters} />
      ) : (
        <>
          <div className="space-y-5">
            {displayedProjects.map((project) => (
              <ArchiveProjectSection
                key={`${listFilters.search ?? ''}\u0000${listFilters.state ?? ''}\u0000${project.repo}`}
                project={project}
                filters={listFilters}
                revision={revision}
                reads={reads}
                removed={removed}
                held={held}
                busy={busy}
                onUnarchive={unarchive}
                onDelete={prepareDelete}
                onUnarchiveGroup={() => unarchive(undefined, project.repo)}
                onDeleteGroup={() => prepareDelete(undefined, project.repo)}
                onShownCount={setShownCount}
                onNeedsRefresh={setNeedsRefresh}
              />
            ))}
          </div>
          {matchingProjects.length > shownGroups ? (
            <ArchiveAutoLoad key={shownGroups} onLoad={showNextProjects} />
          ) : null}
          <div
            {...{ [FLIP_KEY]: 'summary' }}
            className="mt-6 flex flex-wrap justify-between gap-2 text-[12px] text-gray-500 dark:text-gray-400"
          >
            <span>{t('archive.showing', { count: shownTotal, total })}</span>
            <span>{t('archive.order')}</span>
          </div>
        </>
      )}
      {pendingDelete ? (
        <ArchiveDeleteDialog
          count={pendingDelete.sessions.length}
          skipped={pendingDelete.skipped}
          scope={pendingDelete.scope}
          titles={pendingDelete.sessions.slice(0, 3).map((session) => session.title)}
          busy={busy === 'delete'}
          scratchJobIds={scratchJobIds(pendingDelete.sessions.map((session) => session.job))}
          error={actionError}
          onCancel={() => {
            clear();
            setPendingDelete(null);
          }}
          onConfirm={() => confirmDelete(pendingDelete.sessions)}
        />
      ) : null}
    </ArchivePage>
  );
}
