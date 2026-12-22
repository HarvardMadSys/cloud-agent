'use client';
import Link from 'next/link';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useAuth, useT } from '@/components/providers';
import { useKeyboardShortcuts } from '@/components/features/settings/keyboardShortcutPreferences';
import { SettingsSidebar } from '@/components/features/settings/SettingsSidebar';
import { AdminSidebar } from '@/components/features/admin/AdminSidebar';
import { useSidebarRowMotion } from './useSidebarRowMotion';
import { useSidebarScroll } from './useSidebarScroll';
import { AccountMenu } from './AccountMenu';
import { NewTaskIcon, SidebarBrand, SIDEBAR_SECTION_LABEL } from './SidebarBrand';
import { SidebarSearchButton } from './SidebarSearchButton';
import { say } from '@/lib/i18n/translate';
import { useAgentReads } from '../AgentReadProvider';
import { ArchiveDeleteDialog, scratchJobIds } from './ArchiveControls';
import { createProjectRefreshTracker } from './sidebarProjectRefresh';
import { createSidebarReadQueue } from './sidebarReadQueue';
import { sidebarFolders } from './sidebarFolders';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { onAgentRecordsChanged, PUSH_FALLBACK_POLL_MS, useAgentPushLive } from '../agentPush';
import { changesSidebarRows, SIDEBAR_ACTIVITY_REFRESH_MS } from './sidebarRecordChanges';
import { GettingStarted } from './GettingStarted';
import { PaneResizer } from '../PaneResizer';
import { SectionLink } from '../SectionLink';
import { returnToPage, useSectionPath } from '../sectionOpening';
import { useStaleFade } from '../ReconnectingNotice';
import { useAgentProjects } from '../useAgentProjects';
import { useSidebarBackgroundRefresh } from './useSidebarBackgroundRefresh';
import { announcePaneResize, useResizablePane } from '../useResizablePane';
import { useSidebarPreferences, manualOrder } from './sidebarPreferences';
import { withNewProjects, withNewTasks, withViewOption } from './sidebarManualOrder';
import { useSidebarReorder } from './useSidebarReorder';
import { useForkOptions, useForkTree } from './useForkTree';
import { useSearchResults, useSearchShortcut, useSearchState } from './useSidebarSearch';
import { conversationActions, useConversationActionState } from './conversationActions';
import {
  currentConversation,
  useSelectedConversation,
  type SelectedConversation,
} from './useSelectedConversation';
import { flatListRows, pinnedListRows, visibleRows } from './sidebarListRows';
import { SidebarViewMenu, viewChanged } from './SidebarViewMenu';
import { SearchControls } from './SearchControls';
import { AddWorkspace } from './AddWorkspace';
import { ActiveRowSlide } from './ActiveRowBar';
import { useRowGuard } from './useRowGuard';
import { useActiveRowKey } from './useActiveRowKey';
import { useConversationReadState } from './useConversationReadState';
import { useConversationList, type SidebarConversation } from './useConversationList';
import {
  TaskRow,
  ProjectFolder,
  ListStatus,
  reconcileSidebarPins,
  type SidebarPinUpdate,
  type RowActions,
} from './SidebarRows';
import { ErrorText } from '@/components/ui/ErrorText';
export const SIDEBAR_WIDTH_STORAGE_KEY = 'agents.sidebar.width';

/** What takes the task list's place on settings and admin pages. */
function sidebarReplacement(settings?: { backHref: string }, admin?: { backHref: string }) {
  if (settings) return { Sidebar: SettingsSidebar, backHref: settings.backHref };
  if (admin) return { Sidebar: AdminSidebar, backHref: admin.backHref };
  return null;
}
export function AgentsSidebar({
  collapsed = false,
  headerAction,
  settingsNavigation,
  adminNavigation,
}: {
  collapsed?: boolean;
  headerAction?: React.ReactNode;
  settingsNavigation?: { backHref: string };
  adminNavigation?: { backHref: string };
}) {
  const route = usePathname() ?? '';
  const sectionPath = useSectionPath();
  const routeParams = useSearchParams();
  const replacement = sidebarReplacement(settingsNavigation, adminNavigation);
  const active = !replacement;
  // Collapsed, the list keeps what it has read but draws no rows, as behind
  // the settings: opened again it shows them at once and refreshes quietly.
  const shown = active && !collapsed;
  const lastLocation = useRef({ pathname: route, search: routeParams.toString() });
  if (active) lastLocation.current = { pathname: route, search: routeParams.toString() };
  const { pathname, search: queryString } = lastLocation.current;
  const params = new URLSearchParams(queryString);
  const router = useRouter();
  const t = useT();
  // The row menus are not portaled and reach over the task pane, so the dimmed list stands above
  // the pane and its composer (z-10), under the notice (z-40).
  const stale = useStaleFade('z-20');
  const { state } = useAuth();
  const userId = state.user?.id;
  const [shortcuts] = useKeyboardShortcuts(userId);
  const scrollRef = useSidebarScroll(shown, userId);
  const reads = useAgentReads();
  const [preferences, updatePreferences] = useSidebarPreferences(userId);
  const { isUnread, markRead, isReady } = useConversationReadState(userId);
  const knownRows = useMemo(
    () => ({ userId, rows: new Map<string, SidebarConversation>() }),
    [userId],
  ).rows;
  const pinUpdates = useMemo(
    () => ({ userId, updates: new Map<string, SidebarPinUpdate>() }),
    [userId],
  ).updates;
  const pushedRecords = useMemo(
    () => ({ userId, shown: new Map<string, string>() }),
    [userId],
  ).shown;
  const [refresh, setRefresh] = useState(0);
  const refreshRef = useRef(refresh);
  refreshRef.current = refresh;
  const reload = useCallback(() => {
    refreshRef.current += 1;
    setRefresh(refreshRef.current);
  }, []);
  const {
    projects,
    loading: projectsLoading,
    error: projectsError,
    reload: reloadProjects,
  } = useAgentProjects(false, active);
  const { refreshInBackground, reorderInBackground, activityMoved } = useSidebarBackgroundRefresh(
    active,
    reload,
    reloadProjects,
    pathname,
  );

  const [selected, setSelected] = useState<SelectedConversation | null>(null);
  const sessionGeneration = useRef(0);
  const [sessionRefresh, setSessionRefresh] = useState(0);
  const [hiddenThreads, setHiddenThreads] = useState<Set<string>>(new Set());
  const actionState = useConversationActionState(userId);
  const {
    archiving,
    pinning,
    pendingDelete,
    setPendingDelete,
    deletingBusy,
    deleteError,
    actionError,
  } = actionState;
  const searchState = useSearchState();
  const {
    searchOpen,
    setSearchOpen,
    query,
    setQuery,
    debounced,
    scope,
    setScope,
    includeArchived,
    setIncludeArchived,
    searching,
  } = searchState;
  useSidebarRowMotion(scrollRef, { active, collapsed, searching });
  const list = useConversationList({
    userId,
    refresh,
    reorder: activityMoved,
    pinned: false,
    enabled: active && !searching && preferences.group === 'flat',
  });
  const pinnedList = useConversationList({
    userId,
    refresh,
    reorder: activityMoved,
    pinned: true,
    enabled: active && !searching,
  });
  const { tracker: projectRefresh, read: readProjectPage } = useMemo(
    () => ({ userId, tracker: createProjectRefreshTracker(), read: createSidebarReadQueue() }),
    [userId],
  );
  projectRefresh.observe(projects, refresh, activityMoved);
  const [pinnedShown, setPinnedShown] = useState(15);
  const searchInput = useRef<HTMLInputElement>(null);
  const searchButton = useRef<HTMLButtonElement>(null);
  const resultList = useRef<HTMLDivElement>(null);
  const pane = useResizablePane({
    storageKey: SIDEBAR_WIDTH_STORAGE_KEY,
    defaultWidth: 288,
    minWidth: 180,
    maxWidth: 520,
    side: 'start',
    maxViewportFraction: 0.4,
  });
  const current = currentConversation({
    selected,
    pathname,
    userId,
    pinUpdates,
    pinnedList,
    list,
    knownRows,
  });
  const activeKey = useActiveRowKey(current?.key ?? null, pathname, knownRows);
  const activeRepo = pathname === '/' ? params.get('repo') : (current?.job.repo ?? null);
  const search = useSearchResults(searchState, {
    active,
    activeRepo,
    userId,
    refresh,
    activityMoved,
  });
  useEffect(() => {
    announcePaneResize();
  }, [collapsed]);
  useEffect(() => {
    setHiddenThreads(new Set());
    setPinnedShown(15);
  }, [userId]);
  useEffect(
    () =>
      onAgentSessionsChanged((change) => {
        sessionGeneration.current += 1;
        setSessionRefresh(sessionGeneration.current);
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
  useSelectedConversation({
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
  });
  const activityRefresh = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    if (!active) return;
    const unsubscribe = onAgentRecordsChanged((change) => {
      // Tool approvals, usage and queue hints belong to detail panes.
      if (!change.resync && change.jobs.length === 0 && change.threads.length === 0) return;
      if (changesSidebarRows(change, pushedRecords)) {
        if (activityRefresh.current) clearTimeout(activityRefresh.current);
        activityRefresh.current = null;
        refreshInBackground();
        return;
      }
      // Only activity moved, which can only reorder rows: read it at most once per window.
      activityRefresh.current ??= setTimeout(() => {
        activityRefresh.current = null;
        reorderInBackground();
      }, SIDEBAR_ACTIVITY_REFRESH_MS);
    });
    return () => {
      unsubscribe();
      if (activityRefresh.current) clearTimeout(activityRefresh.current);
      activityRefresh.current = null;
    };
  }, [active, pushedRecords, refreshInBackground, reorderInBackground]);
  const pushLive = useAgentPushLive();
  const hasActiveProjects = projects.some((project) => project.active_count > 0);
  useEffect(() => {
    if (!active || !hasActiveProjects) return;
    const timer = setInterval(refreshInBackground, pushLive ? PUSH_FALLBACK_POLL_MS : 10000);
    return () => clearInterval(timer);
  }, [active, hasActiveProjects, pushLive, refreshInBackground]);
  const closeSearch = useSearchShortcut(searchState, {
    active,
    collapsed,
    shortcuts,
    searchInput,
    searchButton,
  });
  const registerRows = useCallback(
    (sourceRows: SidebarConversation[], loadedRefresh: number | null) => {
      const rows = reconcileSidebarPins(sourceRows, pinUpdates, loadedRefresh);
      if (!rows.length) return;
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
      updatePreferences((old) => withNewTasks(old, rows));
    },
    [updatePreferences, knownRows, pinUpdates],
  );
  useEffect(() => {
    registerRows(list.rows, list.loadedRefresh);
  }, [list.rows, list.loadedRefresh, registerRows]);
  useEffect(() => {
    registerRows(pinnedList.rows, pinnedList.loadedRefresh);
  }, [pinnedList.rows, pinnedList.loadedRefresh, registerRows]);
  const baseFolders = useMemo(
    () =>
      sidebarFolders(
        projects,
        preferences.addedProjects,
        preferences.group === 'flat' ? list.rows : [],
        activeRepo,
      ),
    [projects, list.rows, activeRepo, preferences.group, preferences.addedProjects],
  );
  useEffect(() => {
    updatePreferences((old) => withNewProjects(old, baseFolders));
  }, [baseFolders, updatePreferences]);
  const folders =
    preferences.order === 'manual'
      ? manualOrder(baseFolders, preferences.projects, (p) => p.repo)
      : baseFolders;
  const defaultRepo = activeRepo ?? folders[0]?.repo;
  const { announcement, reorderProps, orderedRows, taskReorder, treeReorder } = useSidebarReorder(
    preferences,
    updatePreferences,
    searching,
    t,
  );
  const guard = useRowGuard(scrollRef);
  const { archiveConversation, requestDelete, confirmDelete, setConversationPinned } =
    conversationActions(actionState, {
      activeKey,
      current,
      search,
      knownRows,
      pinUpdates,
      refreshRef,
      router,
      t,
      reload,
      reloadProjects,
      setSelected,
      setHiddenThreads,
      holdRows: guard.hold,
    });
  const actions: RowActions = {
    activeKey,
    isUnread: (row) => isReady(row) && isUnread(row),
    onRead: markRead,
    archiving,
    pinning,
    deleting: pendingDelete?.key ?? null,
    held: guard.held,
    onArchive: archiveConversation,
    onSetPinned: setConversationPinned,
    onDelete: requestDelete,
  };
  const flatRows = orderedRows(flatListRows(list, pinUpdates, current, hiddenThreads), 'flat');
  const forks = useForkOptions(preferences, updatePreferences, pane.width, activeKey, pathname);
  const flatTree = useForkTree(flatRows, forks, activeKey);
  const pinnedRows = orderedRows(
    pinnedListRows(pinnedList, pinUpdates, current, hiddenThreads),
    'pinned',
  );
  const pinnedSelectedIndex = pinnedRows.findIndex((row) => row.key === activeKey);
  const visiblePinned = pinnedRows.slice(0, Math.max(pinnedShown, pinnedSelectedIndex + 1));
  return (
    <>
      {replacement && !collapsed && (
        <replacement.Sidebar
          collapsed={collapsed}
          headerAction={headerAction}
          pane={pane}
          backHref={replacement.backHref}
        />
      )}
      <aside
        id={shown ? 'agents-sidebar' : undefined}
        hidden={!shown}
        style={{ width: pane.width }}
        // A phone's list arrives with its frame instead (`AgentsShell`).
        className={`${shown ? 'md:ui-enter flex' : 'hidden'} min-h-0 shrink-0 flex-col bg-surface-muted ${stale}`}
      >
        <SidebarBrand action={shown && headerAction} />
        {/* Under a phone's header the list has no top row of its own, so it keeps a margin. */}
        <div
          ref={scrollRef}
          // Positioned, so a row's place in the list can be read from the layout
          // and a row that left can be drawn where it was (`useFlipRows`).
          className={`relative min-h-0 flex-1 overflow-y-auto px-2 pb-2 ${headerAction ? '' : 'pt-2'}`}
        >
          <ActiveRowSlide on={activeKey} list={scrollRef} />
          {/* Prefetched in full, page and all, so the click does not wait for the server. */}
          <Link
            href="/"
            prefetch
            onNavigate={() => returnToPage('/')}
            aria-current={sectionPath === '/' ? 'page' : undefined}
            className="ui-focus-ring flex min-h-9 items-center gap-2.5 rounded-md bg-surface-raised px-2 text-[13.5px] font-medium leading-5 text-foreground shadow-xs ring-1 ring-inset ring-border transition-[background-color,box-shadow] hover:ring-border-control active:bg-surface-hover [@media(pointer:coarse)]:min-h-11"
          >
            <NewTaskIcon />
            {t('sidebar.newTask')}
          </Link>

          {!searching && (pinnedRows.length > 0 || pinnedList.error) && (
            <section aria-labelledby="sidebar-pinned-heading" className="mt-5">
              <h2
                id="sidebar-pinned-heading"
                className={`${SIDEBAR_SECTION_LABEL} flex min-h-8 items-center px-2`}
              >
                {t('sidebar.pinned')}
              </h2>
              <div className="space-y-px">
                {(shown ? visiblePinned : []).map((row) => (
                  <TaskRow
                    key={row.key}
                    row={row}
                    flat
                    {...actions}
                    reorderProps={taskReorder(pinnedRows, row, 'pinned')}
                  />
                ))}
                <ListStatus
                  loading={pinnedList.showLoading}
                  error={pinnedList.error}
                  empty={false}
                  more={pinnedRows.length > visiblePinned.length || Boolean(pinnedList.cursor)}
                  onMore={() => {
                    setPinnedShown((value) => value + 15);
                    if (pinnedRows.length <= visiblePinned.length + 15) pinnedList.loadMore();
                  }}
                  onRetry={pinnedList.reload}
                />
              </div>
            </section>
          )}

          <div className="mt-5 flex min-h-8 flex-wrap items-center justify-between gap-x-2 pl-2">
            <span className={SIDEBAR_SECTION_LABEL}>{t('sidebar.projects')}</span>
            <div className="ml-auto flex items-center">
              <SidebarSearchButton
                buttonRef={searchButton}
                open={searchOpen}
                viewChanged={viewChanged(preferences)}
                shortcut={shortcuts.search}
                onClick={() => {
                  if (searchOpen) closeSearch();
                  else setSearchOpen(true);
                }}
              />
              <AddWorkspace
                userId={userId}
                existing={baseFolders.map((folder) => folder.repo)}
                onSelect={(repo) => {
                  closeSearch();
                  updatePreferences((old) => ({
                    ...old,
                    group: 'project',
                    addedProjects: [...new Set([...old.addedProjects, repo])],
                    expanded: { ...old.expanded, [repo]: true },
                  }));
                }}
              />
            </div>
          </div>
          {searchOpen && (
            <SearchControls
              inputRef={searchInput}
              query={query}
              onQueryChange={setQuery}
              scope={scope}
              onScopeChange={setScope}
              activeRepo={activeRepo}
              includeArchived={includeArchived}
              onIncludeArchivedChange={setIncludeArchived}
              onClose={closeSearch}
              viewMenu={
                <SidebarViewMenu
                  value={preferences}
                  onChange={(field, value) =>
                    updatePreferences((old) =>
                      withViewOption(old, field, value, knownRows, baseFolders),
                    )
                  }
                />
              }
              onInputKeyDown={(event) => {
                if (['ArrowDown', 'Enter'].includes(event.key)) {
                  event.preventDefault();
                  const first =
                    resultList.current?.querySelector<HTMLAnchorElement>('[data-search-result]');
                  if (event.key === 'Enter') first?.click();
                  else first?.focus();
                }
              }}
            />
          )}
          {actionError && (
            <ErrorText role="alert" className="px-2 text-[12px]">
              {say(t, actionError)}
            </ErrorText>
          )}
          {projectsError && (
            <ErrorText role="alert" className="px-2 text-[12px]">
              {say(t, projectsError)}{' '}
              <button onClick={reloadProjects} className="underline">
                {t('sidebar.retry')}
              </button>
            </ErrorText>
          )}
          {searching ? (
            <div
              ref={resultList}
              onKeyDown={(event) => {
                if (event.key === 'Escape') {
                  event.preventDefault();
                  event.stopPropagation();
                  closeSearch();
                  return;
                }
                if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
                event.preventDefault();
                const items = [
                  ...resultList.current!.querySelectorAll<HTMLAnchorElement>(
                    '[data-search-result]',
                  ),
                ];
                const index = items.indexOf(document.activeElement as HTMLAnchorElement);
                const next = items[index + (event.key === 'ArrowDown' ? 1 : -1)];
                if (next) next.focus();
                else if (event.key === 'ArrowUp') searchInput.current?.focus();
              }}
            >
              {shown &&
                debounced === query.trim() &&
                visibleRows(
                  reconcileSidebarPins(search.rows, pinUpdates, search.loadedRefresh),
                  hiddenThreads,
                ).map((row) => (
                  <TaskRow key={row.key} row={row} flat search query={debounced} {...actions} />
                ))}
              <ListStatus
                loading={search.showLoading || debounced !== query.trim()}
                error={search.error}
                empty={!search.rows.length}
                more={Boolean(search.cursor)}
                onMore={search.loadMore}
                onRetry={search.reload}
                search
              />
            </div>
          ) : preferences.group === 'flat' ? (
            <div className="space-y-px">
              {(shown ? flatTree : []).map((entry) => (
                <TaskRow
                  key={entry.row.key}
                  row={entry.row}
                  tree={entry}
                  forks={forks}
                  flat
                  {...actions}
                  reorderProps={treeReorder(entry, 'flat')}
                />
              ))}
              <ListStatus
                loading={list.showLoading}
                error={list.error}
                empty={!flatRows.length}
                more={Boolean(list.cursor)}
                onMore={list.loadMore}
                onRetry={list.reload}
              />
            </div>
          ) : (
            <div className="space-y-px">
              {folders.map((folder) => (
                <ProjectFolder
                  key={folder.repo}
                  repo={folder.repo}
                  active={activeRepo === folder.repo}
                  activeCount={folder.active_count}
                  expanded={preferences.expanded[folder.repo] ?? folder.repo === defaultRepo}
                  onToggle={() =>
                    updatePreferences((old) => ({
                      ...old,
                      expanded: {
                        ...old.expanded,
                        [folder.repo]: !(old.expanded[folder.repo] ?? folder.repo === defaultRepo),
                      },
                    }))
                  }
                  enabled={shown}
                  selected={current?.job.repo === folder.repo ? current : undefined}
                  userId={userId}
                  {...projectRefresh.forRepo(folder.repo)}
                  readPage={readProjectPage}
                  {...actions}
                  hiddenThreads={hiddenThreads}
                  pinUpdates={pinUpdates}
                  registerRows={registerRows}
                  orderRows={orderedRows}
                  taskReorder={treeReorder}
                  forks={forks}
                  reorderProps={reorderProps(
                    'projects',
                    folders.map((p) => p.repo),
                    folder.repo,
                  )}
                />
              ))}
              {!folders.length && (
                <ListStatus
                  loading={list.showLoading || projectsLoading}
                  error={list.error}
                  empty
                  more={false}
                  onMore={list.loadMore}
                  onRetry={list.reload}
                />
              )}
            </div>
          )}
          <span role="status" className="sr-only">
            {announcement}
          </span>
        </div>

        {shown && <GettingStarted />}

        <div className="shrink-0 px-2 pb-2">
          <SectionLink
            href="/archived"
            aria-current={sectionPath === '/archived' ? 'page' : undefined}
            className={`ui-focus-ring flex min-h-9 items-center gap-2.5 rounded-md px-2 text-[13.5px] leading-5 transition-colors [@media(pointer:coarse)]:min-h-11 ${
              sectionPath === '/archived'
                ? 'relative bg-surface-hover font-medium text-foreground before:absolute before:inset-y-2 before:left-0 before:w-0.5 before:rounded-full before:bg-accent active:bg-border'
                : 'text-secondary hover:bg-surface-hover hover:text-foreground active:bg-border'
            }`}
          >
            <svg
              className="h-[15px] w-[15px] shrink-0"
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth={1.3}
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <rect x="2" y="3" width="12" height="3" rx="1" />
              <path d="M3 6v5.5A1.5 1.5 0 0 0 4.5 13h7a1.5 1.5 0 0 0 1.5-1.5V6M6.5 9h3" />
            </svg>
            {t('sidebar.archived')}
          </SectionLink>
          <div aria-hidden="true" className="mx-2 my-2 h-px bg-border" />
          {shown && <AccountMenu variant="sidebar" />}
        </div>
      </aside>
      {shown && <PaneResizer pane={pane} label={t('sidebar.resize')} controls="agents-sidebar" />}
      {shown && pendingDelete ? (
        <ArchiveDeleteDialog
          count={1}
          scope={t('archive.scopeSession', { title: pendingDelete.job.title })}
          busy={deletingBusy}
          scratchJobIds={scratchJobIds([pendingDelete.job])}
          error={deleteError}
          onCancel={() => setPendingDelete(null)}
          onConfirm={() => void confirmDelete()}
        />
      ) : null}
    </>
  );
}
