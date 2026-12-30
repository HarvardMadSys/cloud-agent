'use client';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentProps,
  type KeyboardEvent,
  type ReactNode,
} from 'react';
import { useAuth, useT } from '@/components/providers';
import { useKeyboardShortcuts } from '@/lib/keyboardShortcutPreferences';
import { SettingsSidebar } from '@/components/features/settings/SettingsSidebar';
import { DeferredAdminSidebar } from '@/components/features/admin/DeferredAdminSidebar';
import { useSidebarRowMotion } from './useSidebarRowMotion';
import { useSidebarScroll } from './useSidebarScroll';
import { AccountMenu } from './AccountMenu';
import { SidebarBrand } from './SidebarBrand';
import { ArchivedTasksLink, NewTaskLink, ProjectsHeading } from './sidebarParts';
import { SidebarSearchButton } from './SidebarSearchButton';
import { say } from '@/lib/i18n/translate';
import { SIDEBAR_WIDTH_STORAGE_KEY, SIDEBAR_WIDTHS } from '@/lib/sidebarPlace';
import { useWasDrawn } from '../opening';
import { useAgentReads } from '../AgentReadProvider';
import { isNamedProject, scratchJobIds } from '@/lib/temporaryWorkspace';
import { DeferredArchiveDeleteDialog } from './DeferredArchiveDeleteDialog';
import { createProjectRefreshTracker } from './sidebarProjectRefresh';
import { createSidebarReadQueue, createSidebarReads } from './sidebarReadQueue';
import { sidebarFolders } from './sidebarFolders';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { DeferredGettingStarted } from './DeferredGettingStarted';
import { useForYou, withoutForYou } from './forYou';
import { PhoneListFoot } from './PhoneListFoot';
import { PhoneListHead } from './PhoneListHead';
import { PaneResizer } from '../PaneResizer';
import { useSectionPath } from '../sectionOpening';
import { useStaleFade } from '../ReconnectingNotice';
import { taskList } from '../taskList';
import { useAgentProjects } from '../useAgentProjects';
import { useSidebarRefresh } from './useSidebarRefresh';
import { announcePaneResize, useResizablePane } from '../useResizablePane';
import { useSidebarPreferences, manualOrder, viewOn } from './sidebarPreferences';
import { withNewProjects, withNewTasks, withViewOption } from './sidebarManualOrder';
import { useSidebarReorder } from './useSidebarReorder';
import { useForkOptions, useForkTree } from './useForkTree';
import {
  useSearchClosesWithList,
  useSearchResults,
  useSearchShortcut,
  useSearchState,
} from './useSidebarSearch';
import {
  conversationActions,
  useConversationActionState,
  usePageActions,
} from './conversationActions';
import {
  currentConversation,
  useSelectedConversation,
  type SelectedConversation,
} from './useSelectedConversation';
import { flatListRows, pinnedListRows } from './sidebarListRows';
import { SidebarViewMenu, viewChanged } from './SidebarViewMenu';
import { SearchControls } from './SearchControls';
import { FlatTasks, PinnedTasks, SearchResults, TasksForYou } from './TaskSections';
import { AddWorkspace } from './AddWorkspace';
import { ActiveRowSlide, ROW_VIEW } from './ActiveRowBar';
import { useRowGuard } from './useRowGuard';
import { useRowPress } from './useRowPress';
import { ARCHIVED_ROW, markedRow, useActiveRowKey } from './useActiveRowKey';
import { useConversationReadState } from './useConversationReadState';
import { useTasksAhead } from './useTasksAhead';
import { useConversationList, type SidebarConversation } from './useConversationList';
import {
  ProjectFolder,
  ListStatus,
  reconcileSidebarPins,
  type SidebarPinUpdate,
  type RowActions,
} from './SidebarRows';
import { ErrorText } from '@/components/ui/ErrorText';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { SCROLL_AREA } from '@/components/ui/ScrollArea';

/** What takes the task list's place on settings and admin pages. */
function sidebarReplacement(settings?: { backHref: string }, admin?: { backHref: string }) {
  if (settings) return { Sidebar: SettingsSidebar, backHref: settings.backHref };
  if (admin) return { Sidebar: DeferredAdminSidebar, backHref: admin.backHref };
  return null;
}
function ListHead({
  phone,
  action,
  ...head
}: ComponentProps<typeof PhoneListHead> & { phone?: boolean; action: ReactNode }) {
  return phone ? <PhoneListHead {...head} /> : <SidebarBrand action={action} />;
}

/** Under the list beside the page; a phone's list has both in its head. */
function ListFoot({ atArchived, shown }: { atArchived: boolean; shown: boolean }) {
  return (
    <div className="shrink-0 px-2 pb-2">
      <ArchivedTasksLink current={atArchived} />
      {shown && (
        <>
          <div aria-hidden="true" className="mx-2 my-2 h-px bg-border" />
          <AccountMenu variant="sidebar" />
        </>
      )}
    </div>
  );
}

export function AgentsSidebar({
  collapsed = false,
  headerAction,
  phone,
  settingsNavigation,
  adminNavigation,
}: {
  collapsed?: boolean;
  headerAction?: ReactNode;
  /** The list lies under the page, whose bar holds the toggle: it has a head of its own. */
  phone?: boolean;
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
  // the pane and its composer (z-10), under the notice (z-40). On a phone the page slides over the
  // list, which stands above it only while a menu is open.
  const stale = useStaleFade(phone ? 'has-[[role=menu]]:z-20' : 'z-20');
  const wasDrawn = useWasDrawn(shown);
  const { state } = useAuth();
  const userId = state.user?.id;
  const [shortcuts] = useKeyboardShortcuts(userId);
  const sidebarRef = useRef<HTMLElement>(null);
  const scrollRef = useSidebarScroll(shown, userId);
  const reads = useAgentReads();
  const [stored, updatePreferences] = useSidebarPreferences(userId);
  const preferences = viewOn(phone, stored);
  const { isUnread, markRead, isReady } = useConversationReadState(userId);
  const knownRows = useMemo(
    () => ({ userId, rows: new Map<string, SidebarConversation>() }),
    [userId],
  ).rows;
  const pinUpdates = useMemo(
    () => ({ userId, updates: new Map<string, SidebarPinUpdate>() }),
    [userId],
  ).updates;
  const [listReads] = useState(createSidebarReads);
  const {
    projects,
    loading: projectsLoading,
    error: projectsError,
    reload: reloadProjects,
  } = useAgentProjects(false, active, listReads.projects);
  useEffect(() => {
    taskList.projects = projectsLoading || projectsError ? undefined : projects;
    taskList.changed?.();
  }, [projects, projectsLoading, projectsError]);
  const { refresh, refreshRef, reload, activityMoved } = useSidebarRefresh({
    active,
    userId,
    pathname,
    hasActiveProjects: projects.some((project) => project.active_count > 0),
    reloadProjects,
    awaited: listReads.awaited,
  });

  const [selected, setSelected] = useState<SelectedConversation | null>(null);
  const sessionGeneration = useRef(0);
  const [sessionRefresh, setSessionRefresh] = useState(0);
  const [hiddenThreads, setHiddenThreads] = useState<Set<string>>(new Set());
  const actionState = useConversationActionState(userId);
  const { busyRows, pendingDelete, setPendingDelete, deletion, actionError } = actionState;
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
  useRowPress(scrollRef);
  const list = useConversationList({
    userId,
    refresh,
    reorder: activityMoved,
    pinned: false,
    // A phone's list picks the tasks for the reader from it in every view.
    enabled: active && !searching && (phone || preferences.group === 'flat'),
    readPage: listReads.conversations,
  });
  const pinnedList = useConversationList({
    userId,
    refresh,
    reorder: activityMoved,
    pinned: true,
    enabled: active && !searching,
    readPage: listReads.conversations,
  });
  const { tracker: projectRefresh, read: readProjectPage } = useMemo(
    () => ({
      userId,
      tracker: createProjectRefreshTracker(),
      read: createSidebarReadQueue(listReads.conversations),
    }),
    [userId, listReads],
  );
  projectRefresh.observe(projects, refresh, activityMoved);
  const searchInput = useRef<HTMLInputElement>(null);
  const searchButton = useRef<HTMLButtonElement>(null);
  const resultList = useRef<HTMLDivElement>(null);
  const pane = useResizablePane({
    storageKey: SIDEBAR_WIDTH_STORAGE_KEY,
    ...SIDEBAR_WIDTHS,
    side: 'start',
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
  const marked = markedRow(activeKey, sectionPath);
  const readTasksAhead = useTasksAhead(shown, knownRows, activeKey);
  const activeRepo = pathname === '/' ? params.get('repo') : (current?.job.repo ?? null);
  const search = useSearchResults(searchState, {
    active,
    activeRepo,
    userId,
    refresh,
    activityMoved,
    readPage: listReads.conversations,
  });
  useEffect(() => {
    announcePaneResize();
  }, [collapsed]);
  useSearchClosesWithList(searchState, phone && collapsed);
  useEffect(() => {
    setHiddenThreads(new Set());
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
      readTasksAhead();
    },
    [updatePreferences, knownRows, pinUpdates, readTasksAhead],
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
      listShown: shown,
    });
  usePageActions({ archiveConversation, requestDelete });
  const actions: RowActions = {
    phone,
    activeKey,
    isUnread: (row) => isReady(row) && isUnread(row),
    onRead: markRead,
    busyRows,
    deleting: pendingDelete?.key ?? null,
    held: guard.held,
    onArchive: archiveConversation,
    onSetPinned: setConversationPinned,
    onDelete: requestDelete,
  };
  const flat = preferences.group === 'flat';
  const flatRows = orderedRows(flatListRows(list, pinUpdates, current, hiddenThreads), 'flat');
  const pinnedRows = orderedRows(
    pinnedListRows(pinnedList, pinUpdates, current, hiddenThreads),
    'pinned',
  );
  const forYou = useForYou(
    Boolean(phone),
    [...pinnedRows, ...flatRows],
    activeKey,
    actions.isUnread,
  );
  const latest = withoutForYou(flatRows, forYou.rows);
  const forks = useForkOptions(preferences, updatePreferences, pane.width, activeKey, pathname);
  const flatTree = useForkTree(latest, forks, activeKey);
  const setView = (field: 'group' | 'order', value: string) =>
    updatePreferences((old) => withViewOption(old, field, value, knownRows, baseFolders));
  const projectNames = baseFolders.map((folder) => folder.repo);
  const addProject = (repo: string) => {
    closeSearch();
    if (isNamedProject(repo)) reloadProjects();
    updatePreferences((old) => ({
      ...old,
      group: 'project',
      groupChosen: true,
      addedProjects: isNamedProject(repo)
        ? old.addedProjects
        : [...new Set([...old.addedProjects, repo])],
      expanded: { ...old.expanded, [repo]: true },
    }));
  };
  const searchProps = {
    inputRef: searchInput,
    query,
    onQueryChange: setQuery,
    scope,
    onScopeChange: setScope,
    activeRepo,
    includeArchived,
    onIncludeArchivedChange: setIncludeArchived,
    onClose: closeSearch,
    onInputKeyDown: (event: KeyboardEvent<HTMLInputElement>) => {
      if (!['ArrowDown', 'Enter'].includes(event.key)) return;
      event.preventDefault();
      const first = resultList.current?.querySelector<HTMLAnchorElement>('[data-search-result]');
      if (event.key === 'Enter') first?.click();
      else first?.focus();
    },
  };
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
      {forYou.reads}
      <aside
        ref={sidebarRef}
        id={shown ? 'agents-sidebar' : undefined}
        hidden={!shown}
        style={{ width: pane.width }}
        // A phone's list arrives with its frame instead (`AgentsShell`).
        className={`${!shown ? 'hidden' : wasDrawn ? 'flex' : 'md:ui-enter flex'} min-h-0 shrink-0 flex-col bg-surface-muted pb-safe-b ${stale}`}
      >
        <ActiveRowSlide on={marked} list={sidebarRef} />
        {shown && (
          <ListHead
            phone={phone}
            action={headerAction}
            view={preferences}
            onViewChange={setView}
            projects={projectNames}
            onAddProject={addProject}
            atArchived={marked === ARCHIVED_ROW}
          />
        )}
        <div
          ref={scrollRef}
          {...ROW_VIEW}
          // Positioned, so a row's place in the list can be read from the layout
          // and a row that left can be drawn where it was (`useFlipRows`).
          className={`relative min-h-0 flex-1 px-2 pb-2 ${SCROLL_AREA}`}
        >
          {phone ? null : <NewTaskLink current={sectionPath === '/'} />}
          {!searching && (
            <TasksForYou
              rows={shown ? forYou.rows : []}
              below={flat ? latest : undefined}
              actions={actions}
            />
          )}
          <PinnedTasks
            key={userId}
            list={pinnedList}
            rows={pinnedRows}
            shown={shown}
            searching={searching}
            actions={actions}
            reorder={(row) => taskReorder(pinnedRows, row, 'pinned')}
          />

          {phone ? null : (
            <>
              <ProjectsHeading>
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
                <AddWorkspace userId={userId} existing={projectNames} onSelect={addProject} />
              </ProjectsHeading>
              {searchOpen && (
                <SearchControls
                  {...searchProps}
                  viewMenu={<SidebarViewMenu value={preferences} onChange={setView} />}
                />
              )}
            </>
          )}
          {actionError && (
            <ErrorText role="alert" className="px-2 text-[12px]">
              {say(t, actionError.message)}
              <span className="block truncate text-secondary">{actionError.subject}</span>
            </ErrorText>
          )}
          {projectsError && (
            <RetryNotice
              layout="inline"
              className="px-2 text-[12px]"
              message={say(t, projectsError)}
              onRetry={reloadProjects}
            />
          )}
          {searching ? (
            <SearchResults
              search={search}
              query={debounced}
              settled={debounced === query.trim()}
              shown={shown}
              hiddenThreads={hiddenThreads}
              pinUpdates={pinUpdates}
              actions={actions}
              field={searchInput}
              resultList={resultList}
              onClose={closeSearch}
            />
          ) : flat ? (
            <FlatTasks
              list={list}
              tree={shown ? flatTree : []}
              empty={!flatRows.length}
              under={forYou.rows.length + pinnedRows.length > 0}
              forks={forks}
              actions={actions}
              reorder={(entry) => treeReorder(entry, 'flat')}
            />
          ) : (
            <div className="space-y-px">
              {folders.map((folder) => (
                <ProjectFolder
                  key={folder.repo}
                  folder={folder}
                  reloadProjects={reloadProjects}
                  active={activeRepo === folder.repo}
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

        {shown && <DeferredGettingStarted />}

        {phone ? (
          <PhoneListFoot
            {...searchProps}
            open={searchOpen}
            onOpen={() => setSearchOpen(true)}
            atNewTask={sectionPath === '/'}
          />
        ) : (
          <ListFoot atArchived={marked === ARCHIVED_ROW} shown={shown} />
        )}
      </aside>
      {shown && <PaneResizer pane={pane} label={t('sidebar.resize')} controls="agents-sidebar" />}
      {active && pendingDelete ? (
        <DeferredArchiveDeleteDialog
          count={1}
          scope={t('archive.scopeSession', { title: pendingDelete.job.title })}
          busy={deletion.busy}
          scratchJobIds={scratchJobIds([pendingDelete.job])}
          error={deletion.error}
          onCancel={() => setPendingDelete(null)}
          onConfirm={() => void confirmDelete(pendingDelete)}
        />
      ) : null}
    </>
  );
}
