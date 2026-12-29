import { choiceFilter, type ListFilter } from '@/components/features/admin/list/listFilters';
import type { ServerName } from '@/lib/api/serverNames';

import {
  DEFAULT_SANDBOX_FILTERS,
  STATE_OPTIONS,
  viewOf,
  type RemovedFilter,
  type SandboxFilters,
} from './filters';
import {
  defaultSortDirection,
  SORT_OPTIONS,
  type SandboxActivityFilter,
  type SandboxSort,
} from './inventory';

/**
 * The Server filter's choices: each host by its server's name, sorted by what it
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

/** What the list can be held to and ordered by besides its search and views, as in its panel. */
export function sandboxListFilters(
  filters: SandboxFilters,
  hosts: { value: string; label: string }[],
  change: (next: Partial<SandboxFilters>) => void,
): ListFilter[] {
  const { state, removed, host, activity, sort } = filters;
  /** A view says these two itself. */
  const unlessInView = (filter: ListFilter): ListFilter =>
    viewOf(filters) ? { ...filter, applied: null } : filter;
  return [
    unlessInView(
      choiceFilter({
        key: 'state',
        label: 'State',
        value: state,
        initial: DEFAULT_SANDBOX_FILTERS.state,
        options: STATE_OPTIONS,
        onChange: (next) => change({ state: next }),
      }),
    ),
    unlessInView(
      choiceFilter<RemovedFilter>({
        key: 'removed',
        label: 'Removed',
        value: removed,
        initial: 'hidden',
        options: [
          { value: 'hidden', label: 'Left out' },
          { value: 'too', label: 'Included' },
          { value: 'only', label: 'Only these' },
        ],
        onChange: (next) => change({ removed: next }),
      }),
    ),
    choiceFilter<SandboxActivityFilter>({
      key: 'activity',
      label: 'Activity',
      value: activity,
      initial: 'all',
      options: [
        { value: 'all', label: 'Any activity' },
        { value: 'executing', label: 'Running a turn' },
        { value: 'idle', label: 'Idle' },
      ],
      onChange: (next) => change({ activity: next }),
    }),
    choiceFilter({
      key: 'host',
      label: 'Server',
      value: host,
      initial: '',
      options: [{ value: '', label: 'Any server' }, ...hosts],
      searchable: hosts.length > 8,
      onChange: (next) => change({ host: next }),
    }),
    choiceFilter({
      key: 'sort',
      label: 'Sort by',
      value: sort.key,
      initial: DEFAULT_SANDBOX_FILTERS.sort.key,
      options: SORT_OPTIONS.map(({ key, label }) => ({ value: key, label })),
      sorts: true,
      onChange: (key) => change({ sort: { key, direction: defaultSortDirection(key) } }),
    }),
    choiceFilter<SandboxSort['direction']>({
      key: 'order',
      label: 'Order',
      value: sort.direction,
      initial: defaultSortDirection(sort.key),
      options: [
        { value: 'asc', label: 'Ascending' },
        { value: 'desc', label: 'Descending' },
      ],
      sorts: true,
      onChange: (direction) => change({ sort: { ...sort, direction } }),
    }),
  ];
}
