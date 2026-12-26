'use client';

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type Dispatch,
  type SetStateAction,
} from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Select } from '@/components/ui/Select';

import { ReadNotice } from '../ReadNotice';
import { sandboxInventory } from '../reads/sandboxes';
import { FINE_PRINT, PAGE_STACK } from '../console';
import { Outlined } from '../outlines';
import { Time, TOOLBAR_SELECT, countOf } from '../shared';
import { DEFAULT_SANDBOX_FILTERS, STATE_OPTIONS, type SandboxFilters } from './filters';
import type { SandboxInventorySnapshot } from './inventorySync';
import type { SandboxObservation } from './present';
import { SandboxesTable, SandboxesTableOutline } from './SandboxesTable';
import { SandboxFilterRow } from './SandboxFilterRow';
import { useSandboxInventory } from './useSandboxInventory';
import { FleetSummary, LiveBatchSandboxManagement } from './SandboxLiveValues';
import { defaultSortDirection, selectSandboxes, type SandboxSortKey } from './inventory';
import { useShownNames } from '../accountNames';
import type { ServerName } from '@/lib/api/serverNames';
import { EmptyState } from '@/components/ui/EmptyState';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { useServerNames } from '../serverNames';

type FilterSetter = Dispatch<SetStateAction<SandboxFilters>>;

/** The filters the page keeps, or the list's own where the page keeps none. */
function useFilters(
  kept?: SandboxFilters,
  onChange?: FilterSetter,
): [SandboxFilters, FilterSetter] {
  const [own, setOwn] = useState(DEFAULT_SANDBOX_FILTERS);
  return [kept ?? own, onChange ?? setOwn];
}

export function SandboxResults({
  onDenied,
  filters: keptFilters,
  onFiltersChange,
  head,
}: {
  onDenied: () => void;
  /** The page's heading, with the list's actions. */
  head?: (actions: ReactNode) => ReactNode;
  /**
   * The filters, where the page keeps them (the Sandboxes page, in its address
   * bar). Without them the list keeps its own, as on Activity, whose address
   * bar is its own.
   */
  filters?: SandboxFilters;
  onFiltersChange?: FilterSetter;
}) {
  const account = useSignedInAccount();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const [revision, setRevision] = useState(0);
  const [filters, setFilters] = useFilters(keptFilters, onFiltersChange);
  const {
    state: stateFilter,
    search,
    host: hostFilter,
    activity: activityFilter,
    sort,
    archived: includeArchived,
  } = filters;
  const keptList = (state: typeof stateFilter, archived: boolean) =>
    sandboxInventory.last(account, state, archived);
  const [snapshot, setSnapshot] = useState<SandboxInventorySnapshot | null>(() =>
    keptList(stateFilter, includeArchived),
  );
  const [autoRefresh, setAutoRefresh] = useState(true);
  const autoRefreshRef = useRef(true);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(() => new Set());
  const [batchBusy, setBatchBusy] = useState(false);
  const batchBusyRef = useRef(false);
  const denyAccess = useCallback(() => {
    setSnapshot(null);
    setDenied(true);
    onDenied();
  }, [onDenied]);
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  const stopped = useCallback(() => {
    // Keep pending and confirmed stops, and pending deletions, visible while the
    // host applies them. A finished deletion leaves this view as a removal does.
    setFilters((current) => ({ ...current, state: 'all' }));
    setRevision((value) => value + 1);
  }, [setFilters]);
  const setBatchRunning = useCallback((busy: boolean) => {
    batchBusyRef.current = busy;
    setBatchBusy(busy);
  }, []);
  const completedBatch = useCallback((ids: string[]) => {
    setSelectedIds((current) => new Set([...current].filter((id) => !ids.includes(id))));
  }, []);

  useSandboxInventory({
    revision,
    stateFilter,
    includeArchived,
    denied,
    denyAccess,
    autoRefreshRef,
    batchBusyRef,
    setLoading,
    setError,
    setSnapshot,
  });

  const servers = useServerNames();
  const hosts = useMemo(
    () => [...new Set(snapshot?.sandboxes.map(({ sandbox }) => sandbox.host) ?? [])].sort(),
    [snapshot],
  );
  const { hostName, ownerName } = useSandboxNames(snapshot?.sandboxes, servers);
  const visibleSandboxes = useMemo(
    () =>
      selectSandboxes(
        snapshot?.sandboxes ?? [],
        { search, host: hostFilter, activity: activityFilter },
        sort,
        { host: hostName, owner: ownerName },
      ),
    [snapshot, search, hostFilter, activityFilter, sort, hostName, ownerName],
  );
  const selectedSandboxes = useMemo(
    () => visibleSandboxes.filter(({ sandbox }) => selectedIds.has(sandbox.id)),
    [visibleSandboxes, selectedIds],
  );
  useEffect(() => {
    // Selection belongs to the visible inventory, including the search and host
    // filters. Hidden rows must never become accidental batch targets.
    const visibleIds = new Set(visibleSandboxes.map(({ sandbox }) => sandbox.id));
    setSelectedIds((current) => {
      const next = new Set([...current].filter((id) => visibleIds.has(id)));
      return next.size === current.size ? current : next;
    });
  }, [visibleSandboxes]);

  const selectSandbox = useCallback((id: string, checked: boolean) => {
    setSelectedIds((current) => {
      const next = new Set(current);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);

  function selectAllVisible(checked: boolean) {
    setSelectedIds(
      checked ? new Set(visibleSandboxes.map(({ sandbox }) => sandbox.id)) : new Set(),
    );
  }
  const stateLabel = STATE_OPTIONS.find(({ value }) => value === stateFilter)?.label ?? stateFilter;

  function sortBy(key: SandboxSortKey) {
    setFilters((current) => ({
      ...current,
      sort: {
        key,
        direction:
          current.sort.key === key
            ? current.sort.direction === 'asc'
              ? 'desc'
              : 'asc'
            : defaultSortDirection(key),
      },
    }));
  }

  if (denied) return null;
  const actions = (
    <>
      <label
        title="Every 30 seconds"
        className="flex min-h-8 items-center gap-2 text-sm text-secondary [@media(pointer:coarse)]:min-h-11"
      >
        <input
          type="checkbox"
          checked={autoRefresh}
          onChange={(event) => {
            autoRefreshRef.current = event.target.checked;
            setAutoRefresh(event.target.checked);
          }}
        />
        Auto-refresh
      </label>
      <Select
        aria-label="Sandbox state"
        value={stateFilter}
        disabled={batchBusy}
        className={TOOLBAR_SELECT}
        onValueChange={(next) => {
          setSnapshot(keptList(next, includeArchived));
          setLoading(true);
          setFilters((current) => ({ ...current, state: next }));
        }}
        options={STATE_OPTIONS}
      />
      <RefreshButton busy={loading || batchBusy} onClick={refresh} />
    </>
  );
  const reading = stateFilter === 'running' ? 'running sandboxes…' : 'sandboxes…';
  return (
    <div className={PAGE_STACK}>
      {/* The page's heading takes the actions at its far end; without one
          (Activity's Sandboxes level) they are a row of their own. */}
      {head ? (
        head(actions)
      ) : (
        <div className="flex flex-wrap items-center justify-end gap-2">{actions}</div>
      )}
      <h2 className="sr-only">
        {stateFilter === 'all' ? 'All sandboxes' : `${stateLabel} sandboxes`}{' '}
        {snapshot && <span>({snapshot.sandboxes.length})</span>}
      </h2>
      <FleetSummary
        sandboxes={snapshot?.sandboxes ?? null}
        shown={visibleSandboxes}
        mixed={stateFilter !== 'running' || includeArchived}
      />
      <SandboxFilterRow
        filters={filters}
        setFilters={setFilters}
        disabled={batchBusy}
        hostChoices={hostOptions(hosts, servers, hostFilter)}
        onSortDirection={() => sortBy(sort.key)}
        onArchived={(archived) => {
          setSnapshot(keptList(stateFilter, archived));
          setLoading(true);
          setFilters((current) => ({ ...current, archived }));
        }}
        count={<ListCount snapshot={snapshot} shown={visibleSandboxes.length} />}
      />
      <LiveBatchSandboxManagement
        selected={selectedSandboxes}
        onDenied={denyAccess}
        onChanged={stopped}
        onCompleted={completedBatch}
        onBusyChange={setBatchRunning}
      />
      <ReadNotice error={error} stale={snapshot !== null} what="sandboxes" onRetry={refresh} />
      <Outlined
        name="admin:sandboxes"
        loading={loading && !snapshot}
        label={`Loading ${reading}`}
        outline={<SandboxesTableOutline />}
        className={PAGE_STACK}
      >
        {/* In the gap over the list, which a refresh every 30 seconds must not push down. */}
        {loading && (
          <p
            role="status"
            className="absolute -top-[1.375rem] left-0 text-xs leading-5 text-secondary"
          >
            Refreshing {reading}
          </p>
        )}
        {snapshot && (
          <SandboxListContent
            snapshot={snapshot}
            stateFilter={stateFilter}
            visibleSandboxes={visibleSandboxes}
            sort={sort}
            onSort={sortBy}
            autoRefresh={autoRefresh}
            onDenied={denyAccess}
            onChanged={stopped}
            selectedIds={selectedIds}
            selectionDisabled={batchBusy}
            onSelect={selectSandbox}
            onSelectAll={selectAllVisible}
            servers={servers}
          />
        )}
      </Outlined>
    </div>
  );
}

function SandboxListContent({
  snapshot,
  stateFilter,
  visibleSandboxes,
  sort,
  onSort,
  autoRefresh,
  onDenied,
  onChanged,
  selectedIds,
  selectionDisabled,
  onSelect,
  onSelectAll,
  servers,
}: {
  snapshot: SandboxInventorySnapshot;
  stateFilter: SandboxFilters['state'];
  visibleSandboxes: SandboxObservation[];
  sort: SandboxFilters['sort'];
  onSort: (key: SandboxSortKey) => void;
  autoRefresh: boolean;
  onDenied: () => void;
  onChanged: () => void;
  selectedIds: Set<string>;
  selectionDisabled: boolean;
  onSelect: (id: string, checked: boolean) => void;
  onSelectAll: (checked: boolean) => void;
  servers: Map<string, ServerName>;
}) {
  if (snapshot.sandboxes.length === 0) {
    return (
      <EmptyState>
        {stateFilter === 'running' ? 'No running sandboxes.' : 'No sandboxes.'}
      </EmptyState>
    );
  }
  if (visibleSandboxes.length === 0) {
    return <EmptyState>No sandboxes match your filters.</EmptyState>;
  }
  return (
    <SandboxesTable
      sandboxes={visibleSandboxes}
      sort={sort}
      onSort={onSort}
      autoRefresh={autoRefresh}
      onDenied={onDenied}
      onChanged={onChanged}
      selectedIds={selectedIds}
      selectionDisabled={selectionDisabled}
      onSelect={onSelect}
      onSelectAll={onSelectAll}
      servers={servers}
    />
  );
}

/** How many rows the filters leave, and when they were read. It keeps its place until then. */
function ListCount({
  snapshot,
  shown,
}: {
  snapshot: SandboxInventorySnapshot | null;
  shown: number;
}) {
  return (
    <span className={`flex flex-wrap gap-x-2 ${FINE_PRINT} ${snapshot ? '' : 'invisible'}`}>
      <span role="status">
        Showing {shown} of {countOf(snapshot?.sandboxes.length ?? 0, 'sandbox', 'sandboxes')}.
      </span>
      <span>
        Last refreshed: <Time value={snapshot?.observedAt ?? new Date().toISOString()} />
      </span>
    </span>
  );
}

/**
 * The Host filter's choices: each host by its server's name, sorted by what it
 * shows, with the host id added where two hosts share a server's name.
 */
export function hostOptions(hosts: string[], servers: Map<string, ServerName>, chosen = '') {
  // A host chosen earlier that the list no longer holds stays choosable.
  const all = chosen && !hosts.includes(chosen) ? [chosen, ...hosts] : hosts;
  const named = all.map((host) => ({ value: host, name: servers.get(host)?.name ?? host }));
  const counts = new Map<string, number>();
  for (const { name } of named) counts.set(name, (counts.get(name) ?? 0) + 1);
  return named
    .map(({ value, name }) => ({
      value,
      label: (counts.get(name) ?? 0) > 1 && name !== value ? `${name} (${value})` : name,
    }))
    .sort((left, right) => left.label.localeCompare(right.label));
}

/** The names the table shows in place of ids: the server of a host, and an owner. */
function useSandboxNames(
  sandboxes: SandboxObservation[] | undefined,
  servers: Map<string, ServerName>,
) {
  const ownerName = useShownNames((sandboxes ?? []).map(({ sandbox }) => sandbox.user_id));
  const hostName = useCallback((host: string) => servers.get(host)?.name, [servers]);
  return { hostName, ownerName };
}
