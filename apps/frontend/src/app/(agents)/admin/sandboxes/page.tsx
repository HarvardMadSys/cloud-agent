'use client';

import Link from 'next/link';
import {
  Fragment,
  Suspense,
  useCallback,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react';

import { clockTime } from '@/components/features/admin/dates';
import { ListArea, ListHead } from '@/components/features/admin/list/ListHead';
import { ListTable } from '@/components/features/admin/list/ListTable';
import { ListToolbar, type ListAction } from '@/components/features/admin/list/ListToolbar';
import { useAuth } from '@/components/providers';
import { buttonClass } from '@/components/ui/Button';
import { GearIcon } from '@/components/features/settings/icons';
import { motionAllowed } from '@/lib/motion';

import { useShownNames } from '../accountNames';
import { useAdminView } from '../adminKept';
import { AdminPage } from '../AdminPage';
import { FINE_PRINT, LIST_LINK } from '../console';
import { overviewSummary } from '../reads/overview';
import { useServerNames } from '../serverNames';
import { subjectHref } from '../settings/subjects';
import { AdminRequired, countOf, Time } from '../shared';
import { useQueryFilters } from '../useQueryFilters';
import { useFailure } from '../useFailure';
import { current, useFigure } from '../useFigure';
import {
  DEFAULT_SANDBOX_FILTERS,
  inView,
  isNarrowed,
  queryFromSandboxFilters,
  sandboxFiltersFromQuery,
  viewOf,
  type SandboxFilters,
} from './filters';
import { defaultSortDirection, selectSandboxes, type SandboxSortKey } from './inventory';
import type { SandboxInventorySnapshot } from './inventorySync';
import { OldReads, type OldRead } from './OldReads';
import type { SandboxObservation } from './present';
import { SandboxActionDialog, type SandboxAsk } from './SandboxActionDialog';
import type { SandboxAction } from './sandboxActions';
import { sandboxColumns, sandboxName } from './sandboxColumns';
import { SandboxFigures } from './SandboxFigures';
import { SandboxMap, type SandboxMapProps } from './SandboxMap';
import { hostOptions, sandboxListFilters } from './sandboxListFilters';
import { wasAccepted, type SandboxResult } from './sandboxReview';
import { useElsewhere, type Match } from './useElsewhere';
import { useFleet } from './useFleet';
import { REFRESH_MS, useSandboxInventory } from './useSandboxInventory';
import { useSilentHosts } from './useSilentHosts';
import { keyOf, useTicks } from './useTicks';

const LABEL = 'Sandboxes';
const ADMINS_ONLY = 'Sandboxes across users are visible to admins only.';
const EMPTY = {
  running: 'No running sandboxes.',
  stopped: 'No stopped sandboxes.',
  removed: 'Nothing has been removed from the list.',
};
const NO_ROWS: SandboxObservation[] = [];

export default function AdminSandboxesPage() {
  const { state } = useAuth();
  return (
    <Suspense fallback={null}>
      <SandboxesView key={state.user?.id ?? 'admin'} />
    </Suspense>
  );
}

function SandboxesView() {
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  if (denied) return <AdminRequired message={ADMINS_ONLY} />;
  return (
    <AdminPage section="sandboxes">
      <ListHead
        title="Sandboxes"
        beside
        actions={
          <Link
            href={subjectHref('sandboxes')}
            prefetch={false}
            aria-label="Sandbox settings"
            className={`${buttonClass('secondary')} max-sm:!px-3 [@media(pointer:coarse)]:min-w-11`}
          >
            <GearIcon />
            <span className="max-sm:hidden">Settings</span>
          </Link>
        }
      />
      <Sandboxes onDenied={onDenied} />
    </AdminPage>
  );
}

const ACTIONS: { kind: SandboxAction; label: string; destructive?: boolean }[] = [
  { kind: 'stop', label: 'Stop' },
  { kind: 'archive', label: 'Remove from the list' },
  { kind: 'restore', label: 'Put back on the list' },
  { kind: 'delete', label: 'Archive and delete', destructive: true },
  { kind: 'discard', label: 'Delete without archive', destructive: true },
];

/** What can be done with the rows that are ticked. Each opens a dialog that asks first. */
function selectionActions(
  rows: SandboxObservation[],
  onAsk: (ask: SandboxAsk, opener: HTMLElement) => void,
): ListAction[] {
  const removed = rows.filter(({ sandbox }) => sandbox.archived_at).length;
  const targets = rows.map(({ sandbox }) => ({ id: sandbox.id, title: sandbox.title ?? null }));
  return ACTIONS.filter(
    ({ kind }) =>
      (kind !== 'restore' || removed > 0) && (kind !== 'archive' || removed < rows.length),
  ).map(({ kind, ...action }) => ({
    ...action,
    onSelect: (opener) => onAsk({ kind, targets }, opener),
  }));
}

/** Where else a search finds sandboxes, each a link: `2 under Stopped · 1 under Removed`. */
function Matches({ matches, onOpen }: { matches: Match[]; onOpen: (match: Match) => void }) {
  return matches.map((match, at) => (
    <Fragment key={match.where}>
      <span className="whitespace-nowrap">
        <button type="button" className={LIST_LINK} onClick={() => onOpen(match)}>
          {match.count} {match.where}
        </button>
        {at < matches.length - 1 ? ' ·' : null}
      </span>{' '}
    </Fragment>
  ));
}

/** Under "No sandboxes match". It has its line while the other lists are read. */
function NothingHere({
  matches,
  failed,
  onOpen,
}: {
  matches: Match[] | null;
  failed: boolean;
  onOpen: (match: Match) => void;
}) {
  let words: ReactNode = 'Looking under the other tabs…';
  if (failed) words = 'The other tabs could not be searched.';
  else if (matches)
    words = matches.length ? <Matches {...{ matches, onOpen }} /> : 'None under the other tabs.';
  return (
    <p role="status" className="text-center">
      {words}
    </p>
  );
}

/** How many rows the filters leave, what a search finds elsewhere, and when they were read. */
function ListCount({
  snapshot,
  shown,
  children,
}: {
  snapshot: SandboxInventorySnapshot;
  shown: number;
  children: ReactNode;
}) {
  const all = snapshot.sandboxes.length;
  return (
    <p className={`flex flex-wrap justify-between gap-x-4 pt-3 ${FINE_PRINT}`}>
      <span role="status">
        {shown === all
          ? countOf(all, 'sandbox', 'sandboxes')
          : `${shown} of ${countOf(all, 'sandbox', 'sandboxes')}`}
        {children ? <> · {children}</> : null}
      </span>
      <span>
        Read <Time value={snapshot.observedAt}>{clockTime(snapshot.observedAt)}</Time>
      </span>
    </p>
  );
}

/**
 * What is asked, and where the focus goes once that is over: back to what asked, or to the box that
 * ticks every row when the bar over ticked rows has gone with the last of them.
 */
function useAsk() {
  const [ask, setAsk] = useState<SandboxAsk | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const open = useCallback((next: SandboxAsk, from: HTMLElement | null = null) => {
    opener.current = from;
    setAsk(next);
  }, []);
  const close = useCallback(() => setAsk(null), []);
  const [returnFocus] = useState<RefObject<HTMLElement>>(() => ({
    get current() {
      if (!opener.current || opener.current.isConnected) return opener.current;
      return document.querySelector<HTMLElement>(`table[aria-label="${LABEL}"] thead input`);
    },
  }));
  return { ask, open, close, returnFocus };
}

/** The list without the sandboxes that are not of it, sorted, by the names the table shows. */
function useRows(
  snapshot: SandboxInventorySnapshot | null,
  filters: SandboxFilters,
  servers: ReturnType<typeof useServerNames>,
) {
  const { search, host, activity, sort, removed } = filters;
  const all = useMemo(() => {
    const read = snapshot?.sandboxes ?? NO_ROWS;
    return removed === 'only' ? read.filter(({ sandbox }) => sandbox.archived_at) : read;
  }, [snapshot, removed]);
  const owner = useShownNames(all.map(({ sandbox }) => sandbox.user_id));
  const silent = useSilentHosts(all, snapshot?.appliedAtMs);
  const rows = useMemo(
    () =>
      selectSandboxes(
        all,
        { search, host, activity },
        sort,
        { host: (id) => servers.get(id)?.name, owner },
        silent,
      ),
    [all, search, host, activity, sort, servers, owner, silent],
  );
  /** Whatever they do, for the counts beside each choice of it. */
  const ofAnyKind = useMemo(() => {
    if (activity === 'all') return rows;
    const names = { host: (id: string) => servers.get(id)?.name, owner };
    return selectSandboxes(all, { search, host, activity: 'all' }, sort, names);
  }, [rows, all, search, host, activity, sort, servers, owner]);
  return { all, rows, ofAnyKind, silent };
}

/** Which list the filters turn to. Search, server and activity only narrow it. */
const listName = ({ state, removed }: SandboxFilters) => `${state}:${removed}`;

/** The map over the list, while that holds the running sandboxes, which are what it draws. */
function MapOfRunning({
  read,
  failed,
  filters,
  ...map
}: {
  /** Every one of them, those that the filters leave, and those that all but Activity leave. */
  read: Record<'all' | 'rows' | 'ofAnyKind', SandboxObservation[]> | null;
  failed: boolean;
  filters: SandboxFilters;
} & Pick<SandboxMapProps, 'silent' | 'hosts' | 'onFilter' | 'onChosen' | 'ticked' | 'onTick'>) {
  if (viewOf(filters) !== 'running' || (!read && failed)) return null;
  const kept = read && isNarrowed(filters) ? new Set(read.rows.map(keyOf)) : null;
  return (
    <SandboxMap
      {...map}
      running={read && read.all}
      kept={kept}
      counted={read?.ofAnyKind ?? NO_ROWS}
      host={filters.host}
      activity={filters.activity}
    />
  );
}

function Sandboxes({ onDenied }: { onDenied: () => void }) {
  const [filters, setFilters] = useQueryFilters(sandboxFiltersFromQuery, queryFromSandboxFilters);
  const change = useCallback(
    (next: Partial<SandboxFilters>) => setFilters((current) => ({ ...current, ...next })),
    [setFilters],
  );
  const { state, removed, sort } = filters;
  const { snapshot, error, loading, refresh } = useSandboxInventory(
    state,
    removed !== 'hidden',
    onDenied,
  );
  const failure = useFailure(error, loading);
  const servers = useServerNames();
  const { all, rows, ofAnyKind, silent: silentHosts } = useRows(snapshot, filters, servers);
  const fleet = useFleet(filters, { snapshot, error }, onDenied);
  const overview = useFigure(useAdminView(overviewSummary), REFRESH_MS, onDenied);
  const elsewhere = useElsewhere(filters, { snapshot, error }, servers, onDenied);
  const ticks = useTicks(snapshot && rows, loading, listName(filters));
  const { ask, open, close, returnFocus } = useAsk();
  const columns = useMemo(
    () =>
      sandboxColumns({
        servers,
        silent: silentHosts,
        sort: sort.key,
        removed: removed === 'too',
        onAsk: open,
      }),
    [servers, silentHosts, sort.key, removed, open],
  );
  const old: OldRead[] = [...fleet.old];
  if (snapshot && error !== null)
    old.unshift({ what: 'list', readAt: Date.parse(snapshot.observedAt), reason: error });

  function reload() {
    refresh();
    fleet.refresh();
    elsewhere?.refresh();
    overview.retry();
  }

  function done(results: SandboxResult[]) {
    // What waits for a server stays in sight while it does: it leaves the view it was in.
    const waits = results.some(({ status }) => status === 'requested');
    const next: SandboxFilters = waits ? { ...filters, state: 'all' } : filters;
    ticks.tick(
      results.filter(wasAccepted).map(({ id }) => id),
      false,
      listName(next),
    );
    if (waits) change({ state: next.state });
    reload();
  }

  function sortBy(key: string) {
    const next = key as SandboxSortKey;
    const turned = sort.direction === 'asc' ? 'desc' : 'asc';
    change({
      sort: { key: next, direction: sort.key === next ? turned : defaultSortDirection(next) },
    });
  }

  const clear = () =>
    setFilters({ ...DEFAULT_SANDBOX_FILTERS, ...inView(viewOf(filters) ?? 'running') });
  const hosts = useMemo(() => [...new Set(all.map(({ sandbox }) => sandbox.host))], [all]);
  const serverChoices = hostOptions(hosts, servers, filters.host);
  const silent = useSilentHosts(fleet.running ?? NO_ROWS, fleet.readAtMs);
  const list = useRef<HTMLDivElement>(null);
  const goTo = ({ held }: Match) => change({ ...held, activity: 'all' });
  return (
    <>
      <SandboxFigures running={fleet.running} silent={silent} overview={current(overview)} />
      <OldReads reads={old} busy={loading} onRetry={reload} />
      <MapOfRunning
        read={snapshot && { all, rows, ofAnyKind }}
        failed={failure !== null}
        filters={filters}
        silent={silent}
        hosts={serverChoices}
        onFilter={change}
        onChosen={() => {
          const top = list.current;
          top?.scrollIntoView?.({
            block: 'start',
            behavior: motionAllowed(top) ? 'smooth' : 'auto',
          });
        }}
        ticked={ticks.ids}
        onTick={ticks.tick}
      />
      <div ref={list} className="scroll-mt-4">
        <ListArea>
          <ListToolbar
            search={{
              label: 'Search sandboxes',
              placeholder: 'Task, repository, owner or server',
              value: filters.search,
              onChange: (search) => change({ search }),
            }}
            views={{
              name: 'sandboxes',
              items: [
                { value: 'running', label: 'Running', count: fleet.counts.running },
                { value: 'stopped', label: 'Stopped', count: fleet.counts.stopped },
                { value: 'removed', label: 'Removed', count: fleet.counts.removed },
              ],
              current: viewOf(filters),
              onChange: (view) => change(inView(view)),
            }}
            filters={sandboxListFilters(filters, serverChoices, change)}
            onClearFilters={clear}
            onRefresh={reload}
            refreshing={loading}
            selection={{
              count: ticks.ticked.length,
              actions: selectionActions(ticks.ticked, open),
              held: ticks.waiting,
              onClear: ticks.clear,
            }}
          />
          <ListTable
            name="admin:sandboxes"
            label={LABEL}
            what="sandboxes"
            columns={columns}
            rows={snapshot && rows}
            rowKey={keyOf}
            loading={loading}
            error={error}
            onRetry={reload}
            sort={{ ...sort, onSort: sortBy }}
            ticks={{ ticked: ticks.ids, onTick: ticks.tick, name: sandboxName }}
            filtered={all.length > 0 || isNarrowed(filters)}
            onClearFilters={clear}
            empty={EMPTY[viewOf(filters) ?? 'running']}
            elsewhere={elsewhere && <NothingHere {...elsewhere} onOpen={goTo} />}
            more={
              snapshot ? (
                <ListCount snapshot={{ ...snapshot, sandboxes: all }} shown={rows.length}>
                  {rows.length > 0 && elsewhere?.matches?.length ? (
                    <Matches matches={elsewhere.matches} onOpen={goTo} />
                  ) : null}
                </ListCount>
              ) : null
            }
          />
        </ListArea>
      </div>
      {ask ? (
        <SandboxActionDialog
          ask={ask}
          onDenied={onDenied}
          onDone={done}
          onClose={close}
          returnFocus={returnFocus}
        />
      ) : null}
    </>
  );
}
