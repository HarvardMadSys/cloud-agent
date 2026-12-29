'use client';

import Link from 'next/link';
import { Suspense, useCallback, useMemo, useState } from 'react';

import { ListArea, ListHead, ListStale } from '@/components/features/admin/list/ListHead';
import { ListTable } from '@/components/features/admin/list/ListTable';
import { ListToolbar } from '@/components/features/admin/list/ListToolbar';
import { useAuth } from '@/components/providers';
import { Button, buttonClass } from '@/components/ui/Button';
import { GearIcon } from '@/components/features/settings/icons';
import { usePoll } from '@/lib/usePoll';

import { useShownNames } from '../accountNames';
import { useAdminView } from '../adminKept';
import { AdminPage } from '../AdminPage';
import { FINE_PRINT } from '../console';
import { sandboxCounts, sandboxInventory } from '../reads/sandboxes';
import { useServerNames } from '../serverNames';
import { AdminRequired, countOf, Time } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { useQueryFilters } from '../useQueryFilters';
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
import type { SandboxObservation } from './present';
import { SandboxActionDialog, type SandboxAsk } from './SandboxActionDialog';
import type { SandboxAction } from './sandboxActions';
import { sandboxColumns, sandboxName } from './sandboxColumns';
import { SandboxFigures } from './SandboxFigures';
import { hostOptions, sandboxListFilters } from './sandboxListFilters';
import { wasAccepted, type SandboxResult } from './sandboxReview';
import { REFRESH_MS, useSandboxInventory } from './useSandboxInventory';

const ADMINS_ONLY = 'Sandboxes across users are visible to admins only.';
const SETTINGS = '/admin/settings?tab=sandbox';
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
            href={SETTINGS}
            prefetch={false}
            aria-label="Sandbox settings"
            className={`${buttonClass('secondary')} max-sm:!px-3`}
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

const keyOf = ({ sandbox }: SandboxObservation) => sandbox.id;

/** The running sandboxes, which the figures count, and how many the other views have. */
function useFleet(filters: SandboxFilters, listed: SandboxInventorySnapshot | null, again: number) {
  const inList = viewOf(filters) === 'running';
  const ignoreDenied = useCallback(() => {}, []);
  const [polled, setPolled] = useState(0);
  usePoll(() => setPolled((value) => value + 1), REFRESH_MS);
  const counts = useAdminRead(useAdminView(sandboxCounts), again + polled, ignoreDenied);
  const running = useAdminRead(
    useAdminView(sandboxInventory, 'running', false),
    again + polled,
    ignoreDenied,
    !inList,
  );
  return { running: inList ? listed : running.data, counts: counts.data };
}

const ACTIONS: { kind: SandboxAction; label: string; danger?: boolean }[] = [
  { kind: 'stop', label: 'Stop' },
  { kind: 'archive', label: 'Remove from the list' },
  { kind: 'restore', label: 'Put back on the list' },
  { kind: 'delete', label: 'Archive and delete', danger: true },
  { kind: 'discard', label: 'Delete without archive', danger: true },
];

/** What can be done with the rows that are ticked. Each opens a dialog that asks first. */
function SelectionActions({
  rows,
  onAsk,
}: {
  rows: SandboxObservation[];
  onAsk: (ask: SandboxAsk) => void;
}) {
  const removed = rows.filter(({ sandbox }) => sandbox.archived_at).length;
  const offered = ACTIONS.filter(
    ({ kind }) =>
      (kind !== 'restore' || removed > 0) && (kind !== 'archive' || removed < rows.length),
  );
  return (
    <>
      {offered.map(({ kind, label, danger }) => (
        <Button
          key={kind}
          size="sm"
          onClick={() =>
            onAsk({
              kind,
              targets: rows.map(({ sandbox }) => ({
                id: sandbox.id,
                title: sandbox.title ?? null,
              })),
            })
          }
          className={`shrink-0 ${danger ? '!text-status-error' : ''}`}
        >
          {label}
        </Button>
      ))}
    </>
  );
}

/** How many rows the filters leave, and when they were read. */
function ListCount({ snapshot, shown }: { snapshot: SandboxInventorySnapshot; shown: number }) {
  const all = snapshot.sandboxes.length;
  return (
    <p className={`flex flex-wrap justify-between gap-x-4 pt-3 ${FINE_PRINT}`}>
      <span role="status">
        {shown === all
          ? countOf(all, 'sandbox', 'sandboxes')
          : `${shown} of ${countOf(all, 'sandbox', 'sandboxes')}`}
      </span>
      <span>
        Read <Time value={snapshot.observedAt} />
      </span>
    </p>
  );
}

/**
 * The rows that are ticked and on screen: one that a filter hides is never acted on. While another
 * list is read (null), those are the rows of the one before, as in the table.
 */
function useTicks(read: SandboxObservation[] | null) {
  const [rows, setRows] = useState(read ?? NO_ROWS);
  if (read && read !== rows) setRows(read);
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set());
  const ticked = useMemo(() => rows.filter((row) => chosen.has(keyOf(row))), [rows, chosen]);
  const keys = useMemo(() => new Set(ticked.map(keyOf)), [ticked]);
  // One that has left the rows does not come back ticked.
  if (keys.size !== chosen.size) setChosen(keys);
  const tick = useCallback((ids: string[], on: boolean) => {
    setChosen((current) => {
      const next = new Set(current);
      for (const id of ids) {
        if (on) next.add(id);
        else next.delete(id);
      }
      return next;
    });
  }, []);
  return { ticked, keys, tick, clear: useCallback(() => setChosen(new Set()), []) };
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
  const rows = useMemo(
    () =>
      selectSandboxes(all, { search, host, activity }, sort, {
        host: (id) => servers.get(id)?.name,
        owner,
      }),
    [all, search, host, activity, sort, servers, owner],
  );
  return { all, rows };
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
  const [again, setAgain] = useState(0);
  const servers = useServerNames();
  const { all, rows } = useRows(snapshot, filters, servers);
  const { running, counts } = useFleet(filters, snapshot, again);
  const { ticked, keys, tick, clear: clearTicks } = useTicks(snapshot && rows);
  const [ask, setAsk] = useState<SandboxAsk | null>(null);
  const columns = useMemo(
    () => sandboxColumns({ servers, sort: sort.key, removed: removed === 'too', onAsk: setAsk }),
    [servers, sort.key, removed],
  );

  function reload() {
    refresh();
    setAgain((value) => value + 1);
  }

  function done(results: SandboxResult[]) {
    tick(
      results.filter(wasAccepted).map(({ id }) => id),
      false,
    );
    // What waits for a server stays in sight while it does: it leaves the view it was in.
    if (results.some(({ status }) => status === 'requested')) change({ state: 'all' });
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
  return (
    <>
      <SandboxFigures running={running?.sandboxes ?? null} />
      {snapshot && error !== null ? (
        <ListStale
          readAt={Date.parse(snapshot.observedAt)}
          reason={error}
          busy={loading}
          onRetry={reload}
        />
      ) : null}
      <ListArea>
        <ListToolbar
          search={{
            label: 'Search sandboxes',
            placeholder: 'Task, repository, owner or server',
            value: filters.search,
            onChange: (search) => change({ search }),
          }}
          views={{
            items: [
              { value: 'running', label: 'Running', count: running?.sandboxes.length ?? null },
              { value: 'stopped', label: 'Stopped', count: counts?.stopped ?? null },
              { value: 'removed', label: 'Removed', count: counts?.removed ?? null },
            ],
            current: viewOf(filters),
            onChange: (view) => change(inView(view)),
          }}
          filters={sandboxListFilters(filters, hostOptions(hosts, servers, filters.host), change)}
          onClearFilters={clear}
          onRefresh={reload}
          refreshing={loading}
          selection={{
            count: ticked.length,
            actions: <SelectionActions rows={ticked} onAsk={setAsk} />,
            onClear: clearTicks,
          }}
        />
        <ListTable
          name="admin:sandboxes"
          label="Sandboxes"
          what="sandboxes"
          columns={columns}
          rows={snapshot && rows}
          rowKey={keyOf}
          loading={loading}
          error={error}
          onRetry={reload}
          sort={{ ...sort, onSort: sortBy }}
          ticks={{ ticked: keys, onTick: tick, name: sandboxName }}
          filtered={all.length > 0 || isNarrowed(filters)}
          onClearFilters={clear}
          empty={EMPTY[viewOf(filters) ?? 'running']}
          more={
            snapshot ? (
              <ListCount snapshot={{ ...snapshot, sandboxes: all }} shown={rows.length} />
            ) : null
          }
        />
      </ListArea>
      {ask ? (
        <SandboxActionDialog
          ask={ask}
          onDenied={onDenied}
          onDone={done}
          onClose={() => setAsk(null)}
        />
      ) : null}
    </>
  );
}
