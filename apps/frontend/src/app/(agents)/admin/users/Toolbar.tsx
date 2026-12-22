'use client';

// The head of the People list, in two rows on the page itself: the search with
// the quick views beside it, then the filters, a way back to every account,
// the number of accounts, the row density and Refresh. The filters live in the
// address bar.

import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { Select } from '@/components/ui/Select';
import type { TranslationKey } from '@/lib/i18n/translate';
import { FILTER_ROW, QUICK_VIEW } from '../console';
import type { Density } from './density';
import { filtersFromQuery, queryFromFilters, type FilterChange, type UserFilters } from './filters';
import { COUNT_VIEWS, FILTERS, SORTS, STATES, translated } from './options';

/** How long typing pauses before it searches, as HybridInference's filter bar. */
const SEARCH_DELAY_MS = 300;
/** A filter's select: sharing the row on a phone, its own width beside the search. */
const SELECT = 'ui-input h-9 min-w-[8.5rem] flex-1 text-sm sm:flex-none';
/** The account state's select, as small as the view pills it sits beside. */
const STATE_SELECT = 'ui-input h-9 rounded-lg px-3 py-0 text-sm';
/** Beside the task list on a small laptop, tighter views leave the account state its place. */
const VIEW_BUTTON = `ui-focus-ring ${QUICK_VIEW} [@container(min-width:44rem)_and_(max-width:50rem)]:gap-1 [@container(min-width:44rem)_and_(max-width:50rem)]:px-1.5`;
/** The list's small outlined buttons: Refresh, Previous and Next. */
export const SMALL_BUTTON =
  'ui-focus-ring h-9 rounded-lg border border-border-control bg-surface px-3 text-sm text-foreground transition-colors hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-50';
const DENSITIES: { value: Density; label: TranslationKey }[] = [
  { value: 'compact', label: 'adminAccounts.density.compact' },
  { value: 'comfortable', label: 'adminAccounts.density.comfortable' },
];

/**
 * The quick views, each with the accounts it counts; one may be the view shown.
 * The account state ends the row: a view sets it with the application status,
 * and the select changes it alone, so every status and state can be combined.
 */
function Views({
  counts,
  filters,
  onChange,
}: {
  counts: Record<string, number> | undefined;
  filters: UserFilters;
  onChange: (change: FilterChange) => void;
}) {
  const t = useT();
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
      <span aria-hidden className="text-xs text-secondary">
        {t('adminAccounts.viewsLabel')}
      </span>
      <div role="group" aria-label={t('adminAccounts.counts')} className="flex flex-wrap gap-0.5">
        {COUNT_VIEWS.map((view) => {
          const active = filters.status === view.status && filters.state === view.state;
          const count = counts ? (counts[view.key] ?? 0) : undefined;
          // Applications waiting are the one count that asks for something.
          const waiting = !active && view.key === 'admission:pending' && !!count;
          return (
            <button
              key={view.key}
              type="button"
              aria-pressed={active}
              onClick={() =>
                onChange((current) => ({ ...current, status: view.status, state: view.state }))
              }
              className={VIEW_BUTTON}
            >
              {t(view.label)}
              {/* Its place is kept before the count is read too: the row must not wrap, and
                  push the list down, when the counts arrive. */}
              <span
                className={`${view.most ? 'min-w-[3ch]' : 'min-w-[2ch]'} text-left tabular-nums ${
                  waiting ? 'font-semibold text-status-info' : 'font-normal text-muted'
                }`}
              >
                {count}
              </span>
            </button>
          );
        })}
      </div>
      <Select
        className={STATE_SELECT}
        aria-label={t('adminAccounts.accountState')}
        value={filters.state}
        onValueChange={(state) => onChange((current) => ({ ...current, state }))}
        options={translated(STATES, t)}
      />
    </div>
  );
}

function DensityToggle({
  density,
  onDensity,
}: {
  density: Density;
  onDensity: (density: Density) => void;
}) {
  const t = useT();
  return (
    <div className="flex items-center gap-2">
      <span aria-hidden className="hidden text-xs text-secondary sm:inline">
        {t('adminAccounts.density')}
      </span>
      <div role="group" aria-label={t('adminAccounts.density')} className="inline-flex gap-0.5">
        {DENSITIES.map((option) => (
          <button
            key={option.value}
            type="button"
            aria-pressed={density === option.value}
            onClick={() => onDensity(option.value)}
            className={`ui-focus-ring ${QUICK_VIEW}`}
          >
            {t(option.label)}
          </button>
        ))}
      </div>
    </div>
  );
}

function SearchIcon() {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 20 20"
      fill="currentColor"
      className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted"
    >
      <path
        fillRule="evenodd"
        d="M9 3.5a5.5 5.5 0 100 11 5.5 5.5 0 000-11zM2 9a7 7 0 1112.452 4.391l3.328 3.329a.75.75 0 11-1.06 1.06l-3.329-3.328A7 7 0 012 9z"
        clipRule="evenodd"
      />
    </svg>
  );
}

export function Toolbar({
  filters,
  onChange,
  counts,
  total,
  loading,
  onRefresh,
  density,
  onDensity,
}: {
  filters: UserFilters;
  onChange: (change: FilterChange) => void;
  counts: Record<string, number> | undefined;
  /** Undefined until the first answer. */
  total: number | undefined;
  loading: boolean;
  onRefresh: () => void;
  density: Density;
  onDensity: (density: Density) => void;
}) {
  const t = useT();
  const [search, setSearch] = useState(filters.q);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  // Typing settles into the address bar once it pauses; a search that arrives
  // there another way (a link, back and forward) fills the box.
  const type = (value: string) => {
    setSearch(value);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      const q = value.trim();
      onChange((current) => (current.q === q ? current : { ...current, q }));
    }, SEARCH_DELAY_MS);
  };
  useEffect(() => {
    setSearch((current) => (current.trim() === filters.q ? current : filters.q));
  }, [filters.q]);
  const filtered = queryFromFilters(filters) !== '' || search.trim() !== '';
  const clear = () => {
    // A search still waiting to settle would otherwise land after the clear.
    window.clearTimeout(timer.current);
    setSearch('');
    onChange(filtersFromQuery(''));
  };
  return (
    <div className="flex flex-col gap-3">
      <div className={`${FILTER_ROW} gap-x-4 [container-type:inline-size]`}>
        <div className="relative w-full sm:w-72 sm:max-w-80 sm:grow">
          <SearchIcon />
          <input
            className="ui-input h-9 w-full text-ellipsis pl-8 text-sm"
            type="search"
            aria-label={t('adminAccounts.search')}
            placeholder={t('adminAccounts.searchPlaceholder')}
            maxLength={320}
            value={search}
            onChange={(e) => type(e.target.value)}
          />
        </div>
        <Views counts={counts} filters={filters} onChange={onChange} />
      </div>
      <div className={FILTER_ROW}>
        <div className="flex w-full flex-wrap gap-2 sm:w-auto">
          <Select
            className={SELECT}
            aria-label={t('adminAccounts.applicationStatus')}
            value={filters.status}
            onValueChange={(status) => onChange((current) => ({ ...current, status }))}
            options={translated(FILTERS, t)}
          />
          <Select
            className={SELECT}
            aria-label={t('adminAccounts.sortLabel')}
            value={filters.sort}
            onValueChange={(sort) => onChange((current) => ({ ...current, sort }))}
            options={translated(SORTS, t)}
          />
        </div>
        {filtered && (
          <button
            type="button"
            onClick={clear}
            className="ui-focus-ring h-9 rounded-lg px-2.5 text-sm text-secondary transition-colors hover:bg-surface-hover hover:text-foreground"
          >
            {t('adminAccounts.clearFilters')}
          </button>
        )}
        <div className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-2">
          <span
            className={`text-xs tabular-nums text-muted ${total === undefined ? 'invisible' : ''}`}
          >
            {t(total === 1 ? 'adminAccounts.totalOne' : 'adminAccounts.total', {
              count: total ?? 0,
            })}
          </span>
          <DensityToggle density={density} onDensity={onDensity} />
          <button type="button" className={SMALL_BUTTON} disabled={loading} onClick={onRefresh}>
            {t('adminAccounts.refresh')}
          </button>
        </div>
      </div>
    </div>
  );
}
