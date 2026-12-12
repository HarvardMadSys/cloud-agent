// The Sandboxes page's filters, kept in the address bar as Teams' and People's
// are: Back from a sandbox, a reload or a shared link opens the same list.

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
  { value: 'cold', label: 'Cold (checkpoint only)' },
  { value: 'restoring', label: 'Restoring' },
];

const ACTIVITIES: readonly SandboxActivityFilter[] = ['all', 'executing', 'idle'];

export interface SandboxFilters {
  state: AdminSandboxState | 'all';
  search: string;
  host: string;
  activity: SandboxActivityFilter;
  sort: SandboxSort;
  /** Whether removed sandboxes are listed too. */
  archived: boolean;
}

export const DEFAULT_SANDBOX_FILTERS: SandboxFilters = {
  state: 'running',
  search: '',
  host: '',
  activity: 'all',
  sort: { key: 'id', direction: 'asc' },
  archived: false,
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
    archived: params.get('archived') === '1',
  };
}

/** The query for these filters, leaving out every default. */
export function queryFromSandboxFilters(filters: SandboxFilters): string {
  const { state, search, host, activity, sort, archived } = filters;
  const params = new URLSearchParams();
  if (state !== 'running') params.set('state', state);
  if (search) params.set('q', search);
  if (host) params.set('host', host);
  if (activity !== 'all') params.set('activity', activity);
  if (sort.key !== 'id') params.set('sort', sort.key);
  if (sort.direction !== defaultSortDirection(sort.key)) params.set('order', sort.direction);
  if (archived) params.set('archived', '1');
  return params.toString();
}
