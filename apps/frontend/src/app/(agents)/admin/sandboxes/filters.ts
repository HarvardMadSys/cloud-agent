// The Sandboxes page's filters, kept in its address: Back from a sandbox, a reload or a shared
// link opens the same list.

import type { AdminSandboxState } from '@/lib/api/adminSandboxes';

import {
  defaultSortDirection,
  SORT_OPTIONS,
  type SandboxActivityFilter,
  type SandboxSort,
} from './inventory';

export const STATE_OPTIONS: { value: AdminSandboxState | 'all'; label: string }[] = [
  { value: 'running', label: 'Running' },
  { value: 'all', label: 'All states' },
  { value: 'provisioning', label: 'Provisioning' },
  { value: 'starting', label: 'Starting' },
  { value: 'stopping', label: 'Stopping' },
  { value: 'stopped', label: 'Stopped' },
  { value: 'lost', label: 'Lost' },
  { value: 'cold', label: 'Checkpoint only' },
  { value: 'restoring', label: 'Restoring' },
];

const ACTIVITIES: readonly SandboxActivityFilter[] = ['all', 'executing', 'idle'];

export type RemovedFilter = 'hidden' | 'too' | 'only';

/** How the address writes it. Links from before there was a view of them say `archived=1`. */
const REMOVED: Record<RemovedFilter, string | null> = { hidden: null, too: '1', only: 'only' };

export interface SandboxFilters {
  state: AdminSandboxState | 'all';
  search: string;
  host: string;
  activity: SandboxActivityFilter;
  sort: SandboxSort;
  /** Whether those removed from the list are left out, listed too, or listed alone. */
  removed: RemovedFilter;
}

export const DEFAULT_SANDBOX_FILTERS: SandboxFilters = {
  state: 'running',
  search: '',
  host: '',
  activity: 'all',
  sort: { key: 'id', direction: 'asc' },
  removed: 'hidden',
};

/** What a query asks for; a value the page does not offer reads as its default. */
export function sandboxFiltersFromQuery(query: string): SandboxFilters {
  const params = new URLSearchParams(query);
  const key = SORT_OPTIONS.find((option) => option.key === params.get('sort'))?.key ?? 'id';
  const order = params.get('order');
  return {
    state: STATE_OPTIONS.find((option) => option.value === params.get('state'))?.value ?? 'running',
    search: params.get('q') ?? '',
    host: params.get('host') ?? '',
    activity: ACTIVITIES.find((activity) => activity === params.get('activity')) ?? 'all',
    sort: {
      key,
      direction: order === 'asc' || order === 'desc' ? order : defaultSortDirection(key),
    },
    removed:
      (['too', 'only'] as const).find((value) => REMOVED[value] === params.get('archived')) ??
      'hidden',
  };
}

/** The query for these filters, leaving out every default. */
export function queryFromSandboxFilters(filters: SandboxFilters): string {
  const { state, search, host, activity, sort, removed } = filters;
  const params = new URLSearchParams();
  if (state !== 'running') params.set('state', state);
  if (search) params.set('q', search);
  if (host) params.set('host', host);
  if (activity !== 'all') params.set('activity', activity);
  if (sort.key !== 'id') params.set('sort', sort.key);
  if (sort.direction !== defaultSortDirection(sort.key)) params.set('order', sort.direction);
  const archived = REMOVED[removed];
  if (archived) params.set('archived', archived);
  return params.toString();
}

export type SandboxView = 'running' | 'stopped' | 'removed';

const VIEWS: Record<SandboxView, Pick<SandboxFilters, 'state' | 'removed'>> = {
  running: { state: 'running', removed: 'hidden' },
  stopped: { state: 'stopped', removed: 'hidden' },
  removed: { state: 'all', removed: 'only' },
};

/** What the list is held to in a view. */
export const inView = (view: SandboxView) => VIEWS[view];

/** The view that is on, or null for a state that has none, such as Lost. */
export function viewOf({ state, removed }: SandboxFilters): SandboxView | null {
  const views = Object.keys(VIEWS) as SandboxView[];
  return (
    views.find((view) => VIEWS[view].state === state && VIEWS[view].removed === removed) ?? null
  );
}

/** Whether anything besides the view leaves rows out. */
export const isNarrowed = (filters: SandboxFilters): boolean =>
  Boolean(filters.search || filters.host || filters.activity !== 'all' || !viewOf(filters));
