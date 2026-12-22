'use client';

import type { ReactNode } from 'react';

import { Select } from '@/components/ui/Select';

import { FILTER_ROW } from '../console';
import { BUTTON, TOOLBAR_SELECT } from '../shared';
import type { FilterChange } from '../users/filters';
import type { SandboxFilters } from './filters';
import { defaultSortDirection, SORT_OPTIONS, type SandboxActivityFilter } from './inventory';
import { SortMark } from './SortMark';

/**
 * The list's one row of filters: the search, the host and activity it narrows
 * to, how it is sorted, whether removed sandboxes are listed, and at the far
 * end how many rows that leaves.
 */
export function SandboxFilterRow({
  filters,
  setFilters,
  disabled,
  hostChoices,
  onSortDirection,
  onArchived,
  count,
}: {
  filters: SandboxFilters;
  setFilters: (change: FilterChange<SandboxFilters>) => void;
  /** A batch is running: what it was reviewed against must not change under it. */
  disabled: boolean;
  hostChoices: { value: string; label: string }[];
  onSortDirection: () => void;
  onArchived: (archived: boolean) => void;
  /** Always given, unseen until it is known, so the row wraps the same before and after. */
  count: ReactNode;
}) {
  const { search, host, activity, sort, archived } = filters;
  const hasFilters = search !== '' || host !== '' || activity !== 'all';
  return (
    <div className={FILTER_ROW}>
      <input
        type="search"
        aria-label="Search sandboxes"
        value={search}
        disabled={disabled}
        placeholder="Session, repository, owner, host or container…"
        onChange={(event) => {
          const next = event.target.value;
          setFilters((current) => ({ ...current, search: next }));
        }}
        className="ui-input min-w-64 max-w-md flex-[1_1_22rem] text-ellipsis px-3 placeholder:text-muted"
      />
      <Select
        aria-label="Sandbox host"
        value={host}
        disabled={disabled}
        onValueChange={(next) => setFilters((current) => ({ ...current, host: next }))}
        // One width, since the hosts it lists arrive after it is drawn.
        className={`${TOOLBAR_SELECT} w-44`}
        options={[{ value: '', label: 'All hosts' }, ...hostChoices]}
      />
      <Select<SandboxActivityFilter>
        aria-label="Sandbox activity"
        value={activity}
        disabled={disabled}
        onValueChange={(next) => setFilters((current) => ({ ...current, activity: next }))}
        className={TOOLBAR_SELECT}
        options={[
          { value: 'all', label: 'All activity' },
          { value: 'executing', label: 'Executing' },
          { value: 'idle', label: 'Idle' },
        ]}
      />
      {/* One unit: the direction wraps with what it sorts by. */}
      <div className="flex min-w-0 items-center gap-2">
        <label className="flex min-w-0 items-center gap-2 whitespace-nowrap text-xs text-secondary">
          Sort by
          <Select
            aria-label="Sort sandboxes"
            value={sort.key}
            onValueChange={(key) =>
              setFilters((current) => ({
                ...current,
                sort: { key, direction: defaultSortDirection(key) },
              }))
            }
            className={`${TOOLBAR_SELECT} min-w-0`}
            options={SORT_OPTIONS.map(({ key, label }) => ({ value: key, label }))}
          />
        </label>
        <button
          type="button"
          className={`${BUTTON} shrink-0`}
          aria-label={`Sort ${sort.direction === 'asc' ? 'descending' : 'ascending'}`}
          onClick={onSortDirection}
        >
          <SortMark direction={sort.direction} />
          {sort.direction === 'asc' ? 'Ascending' : 'Descending'}
        </button>
      </div>
      {hasFilters && (
        <button
          type="button"
          className={BUTTON}
          disabled={disabled}
          onClick={() =>
            setFilters((current) => ({ ...current, search: '', host: '', activity: 'all' }))
          }
        >
          Clear filters
        </button>
      )}
      <label className="flex min-h-8 items-center gap-2 text-sm text-secondary [@media(pointer:coarse)]:min-h-11">
        <input
          type="checkbox"
          checked={archived}
          disabled={disabled}
          onChange={(event) => onArchived(event.target.checked)}
        />
        Include removed sandboxes
      </label>
      <span className="ml-auto">{count}</span>
    </div>
  );
}
