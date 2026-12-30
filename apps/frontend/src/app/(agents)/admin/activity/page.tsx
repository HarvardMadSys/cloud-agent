'use client';

import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { linkFilter } from '@/components/features/admin/list/listFilters';
import { ListArea, ListHead, ListStale } from '@/components/features/admin/list/ListHead';
import { ListTable, type ListColumn } from '@/components/features/admin/list/ListTable';
import { ListToolbar } from '@/components/features/admin/list/ListToolbar';
import { useAuth } from '@/components/providers';
import { getAdminConversations, type AdminConversationsPage } from '@/lib/api/adminConversations';
import { getAdminRuns, type AdminRunsPage } from '@/lib/api/adminRuns';
import { usePoll } from '@/lib/usePoll';

import { useAccounts } from '../accountNames';
import { useAdminView } from '../adminKept';
import { AdminPage } from '../AdminPage';
import { LoadMore } from '../CursorList';
import { Period } from '../Period';
import { sessions, turns } from '../reads/activity';
import { useHostNames } from '../serverNames';
import { AdminRequired } from '../shared';
import { useCursorPages, type CursorPage, type CursorPages } from '../useCursorPages';
import { useQueryFilters } from '../useQueryFilters';
import { taskColumns, taskState, turnColumns } from './activityColumns';
import { useActivityFilters, type Seen } from './activityListFilters';
import type { RowActs } from './activityMenu';
import {
  isNarrowed,
  queryFromSelection,
  refreshedWindow,
  rowsOf,
  selectionFromQuery,
  UNFINISHED,
  unfiltered,
  withDays,
  withFilters,
  withPicked,
  type ActivityLevel,
  type ActivitySelection,
} from './filters';
import { TurnsByTime } from './TurnsByTime';
import { stepName } from './turnSteps';
import { UserSearch } from './UserSearch';

const VIEWS = [
  { value: 'all', label: 'All' },
  { value: 'running', label: 'Running' },
  { value: 'failed', label: 'Failed' },
  { value: 'succeeded', label: 'Done' },
] as const;

const LEVELS: { value: ActivityLevel; label: string }[] = [
  { value: 'sessions', label: 'Tasks' },
  { value: 'turns', label: 'Turns' },
];

const ACTIVITY_ABOUT =
  'In Turns, “CPU, memory” is the CPU time of the whole turn and the most memory it used at once.';

export default function AdminActivityPage() {
  const { state } = useAuth();
  return (
    <Suspense fallback={null}>
      <Activity key={state.user?.id ?? 'admin'} />
    </Suspense>
  );
}

type Select = (change: (current: ActivitySelection) => ActivitySelection) => void;

function Activity() {
  // Tasks and turns are two readings of one selection: the other tab keeps every filter and the
  // window. A link from Usage or the Overview brings an absolute window, which stays as linked.
  const [view, select] = useQueryFilters(selectionFromQuery, queryFromSelection);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  if (denied) return <AdminRequired />;
  const List = view.level === 'turns' ? TurnList : TaskList;
  return (
    <AdminPage section="activity">
      <ListHead
        title="Activity"
        about={ACTIVITY_ABOUT}
        tabs={{
          label: 'Lists',
          current: view.level,
          items: LEVELS,
          onChange: (level) => select((current) => ({ ...current, level })),
        }}
      />
      {/* A list reads nothing for a broken link, which it asks once. */}
      <List key={view.error} view={view} select={select} onDenied={onDenied} />
    </AdminPage>
  );
}

interface ListProps {
  view: ActivitySelection;
  select: Select;
  onDenied: () => void;
}

/** What the menu of a row does, the same at each drawing. */
function useRowActs(select: Select): Omit<RowActs, 'filters'> {
  const servers = useHostNames();
  return useMemo(
    () => ({ change: (change) => select((current) => withFilters(current, change)), servers }),
    [select, servers],
  );
}

/** How often a list is read again while a turn in it is not over: for each ten pages of it. */
const LIVE_MS = 10_000;
const PAGES_AT_ONCE = 10;

const tasksGoingOn = ({ conversations }: AdminConversationsPage) =>
  conversations
    .filter((task) => UNFINISHED.includes(taskState(task)))
    .map((task) => task.thread_id);
const turnsGoingOn = ({ runs }: AdminRunsPage) =>
  runs.filter((run) => UNFINISHED.includes(run.state)).map((run) => run.id);

/**
 * Keeps the list of `view` current while `goingOn` has rows of it, and tells when one of them no
 * longer is, whichever read said so. Memoize `onOver`.
 */
function useLiveRows<Page extends CursorPage>(
  view: unknown,
  { page, later, readBehind }: CursorPages<Page>,
  goingOn: (page: Page) => string[],
  onOver?: () => void,
) {
  const live = useMemo(() => (page ? goingOn(page) : []), [page, goingOn]);
  const before = useRef({ view, live });
  useEffect(() => {
    if (page === null) return;
    const last = before.current;
    before.current = { view, live };
    if (last.view === view && last.live.some((id) => !live.includes(id))) onOver?.();
  }, [view, page, live, onOver]);
  usePoll(readBehind, live.length > 0 ? LIVE_MS * Math.ceil((later + 1) / PAGES_AT_ONCE) : null);
}

/** The `name` of either list. */
const listName = (what: 'tasks' | 'turns') => `admin:activity:${what}`;

/** Each task with a matching turn, the one with the newest first. */
function TaskList({ view, select, onDenied }: ListProps) {
  const { error } = view;
  const { days, filters } = useMemo(() => rowsOf(view), [view]);
  const [refreshKey, setRefreshKey] = useState(0);
  const first = useAdminView(sessions, days, filters);
  const list = useCursorPages({
    name: listName('tasks'),
    first,
    refreshKey,
    unreadable: error,
    next: async (cursor, last, signal) => {
      const { since, until, read_at } = last;
      const page = await getAdminConversations({ ...filters, since, until, cursor }, signal);
      return { ...page, read_at };
    },
    merge: (previous, next) => ({
      ...next,
      conversations: [...previous.conversations, ...next.conversations],
    }),
    onDenied,
  });
  useLiveRows(first, list, tasksGoingOn);
  const rows = list.page?.conversations ?? null;
  const { since, until } = list.page ?? filters;
  const acts = useRowActs(select);
  const columns = useMemo(
    () => taskColumns({ ...acts, filters: { ...filters, since, until } }),
    [acts, filters, since, until],
  );
  return (
    <Listing
      what="tasks"
      columns={columns}
      rows={rows}
      rowKey={(task) => task.thread_id}
      seen={{
        user_id: (rows ?? []).map((task) => task.user_id),
        runtime: (rows ?? []).map((task) => task.latest_runtime),
        model: (rows ?? []).map((task) => task.latest_model),
        repo: (rows ?? []).flatMap((task) => task.repo ?? []),
      }}
      {...{ list, view, select }}
      onRefresh={() => setRefreshKey((value) => value + 1)}
    />
  );
}

/** Every matching turn, from every task, newest first. */
function TurnList({ view, select, onDenied }: ListProps) {
  const { error } = view;
  const { days, filters } = useMemo(() => rowsOf(view), [view]);
  const [refreshKey, setRefreshKey] = useState(0);
  const first = useAdminView(turns, days, filters);
  const list = useCursorPages({
    name: listName('turns'),
    first,
    refreshKey,
    unreadable: error,
    next: async (cursor, last, signal) => {
      const { since, until, read_at } = last;
      const page = await getAdminRuns({ ...filters, since, until, cursor }, signal);
      return { ...page, read_at };
    },
    merge: (previous, next) => ({ ...next, runs: [...previous.runs, ...next.runs] }),
    onDenied,
  });
  // Those that failed are counted over the list.
  const [over, setOver] = useState(0);
  const onOver = useCallback(() => setOver((value) => value + 1), []);
  useLiveRows(first, list, turnsGoingOn, onOver);
  const rows = list.page?.runs ?? null;
  const { since, until } = list.page ?? filters;
  const acts = useRowActs(select);
  const columns = useMemo(
    () => turnColumns({ ...acts, filters: { ...filters, since, until } }),
    [acts, filters, since, until],
  );
  return (
    <>
      <TurnsByTime
        view={view}
        refreshKey={refreshKey + over}
        onPick={(picked) => select((current) => withPicked(current, picked))}
        onDenied={onDenied}
      />
      <Listing
        what="turns"
        columns={columns}
        rows={rows}
        rowKey={(run) => run.id}
        seen={{
          user_id: (rows ?? []).map((run) => run.user_id),
          runtime: (rows ?? []).map((run) => run.runtime),
          model: (rows ?? []).map((run) => run.model),
          repo: (rows ?? []).flatMap((run) => run.repo ?? []),
        }}
        {...{ list, view, select }}
        onRefresh={() => setRefreshKey((value) => value + 1)}
      />
    </>
  );
}

/** The toolbar over the rows, and the rows, of either list. */
function Listing<Row>({
  what,
  columns,
  rows,
  rowKey,
  seen,
  list,
  view,
  select,
  onRefresh,
}: {
  what: 'tasks' | 'turns';
  columns: ListColumn<Row>[];
  rows: Row[] | null;
  rowKey: (row: Row) => string;
  seen: Seen;
  list: CursorPages<CursorPage & { read_at: number }>;
  view: ActivitySelection;
  select: Select;
  onRefresh: () => void;
}) {
  const { level, filters, picked } = view;
  const { state } = filters;
  // Every row's user in one lookup, with the rows still to be drawn.
  useAccounts(seen.user_id);
  const change = (next: Parameters<typeof withFilters>[1]) =>
    select((current) => withFilters(current, next));
  const listFilters = useActivityFilters(level, filters, seen, change);
  if (picked)
    listFilters.push(
      linkFilter({
        key: 'created',
        // A task is listed for its turns, and may be older than they are.
        label: level === 'turns' ? 'Created' : 'Turns created',
        applied: `${stepName(picked)} UTC`,
        onRemove: () => select((current) => withPicked(current, null)),
      }),
    );
  const clear = () => select(() => unfiltered(level));
  return (
    <>
      {list.page && list.error !== null ? (
        <ListStale
          readAt={list.page.read_at}
          reason={list.error}
          busy={list.reading}
          onRetry={list.retry}
        />
      ) : null}
      <ListArea>
        <ListToolbar
          find={<UserSearch onChoose={(user_id) => change({ user_id })} />}
          views={{
            items: VIEWS,
            // A result that is behind Filter narrows All.
            current: VIEWS.find((item) => item.value === state)?.value ?? 'all',
            onChange: (next) => change({ state: next === 'all' ? undefined : next }),
          }}
          filters={listFilters}
          onClearFilters={clear}
          end={
            <Period
              days={view.days}
              window={view.filters}
              title="When the turns were created"
              onChange={(days) => select((current) => withDays(current, days))}
            />
          }
          onRefresh={() => {
            select(refreshedWindow);
            onRefresh();
          }}
          refreshing={list.reading}
        />
        <ListTable
          name={listName(what)}
          pages={list}
          label={what === 'tasks' ? 'Tasks' : 'Turns'}
          what={what}
          columns={columns}
          rows={rows}
          rowKey={rowKey}
          loading={list.loading}
          error={list.error}
          onRetry={list.retry}
          filtered={isNarrowed(view)}
          onClearFilters={clear}
          empty={`No ${what} in the last 7 days.`}
          more={<LoadMore list={list} what={what} className="pt-3" />}
        />
      </ListArea>
    </>
  );
}
