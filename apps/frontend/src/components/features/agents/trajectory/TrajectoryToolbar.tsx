'use client';

// The one row between the overview and the step list: the filter chips, the
// search, which agent's steps are listed, how many match, the log and the keys.
// It wraps where the column is narrow, beside the inspector or on a phone.

import type { RefObject } from 'react';

import { useT } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import { DownloadIcon } from './taskLog';
import { ShowKeysButton, StepFilterChips } from './TrajectoryFilters';
import type { StepFilter } from './trajectoryNavigation';

const BUTTON =
  'inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg border border-gray-200 px-2.5 text-[12px] text-gray-600 transition-colors hover:border-gray-300 hover:text-gray-900 dark:border-white/10 dark:text-gray-400 dark:hover:border-white/20 dark:hover:text-gray-100';

export function TrajectoryToolbar({
  searchRef,
  singleKeys,
  query,
  onQueryChange,
  filter,
  counts,
  onFilterChange,
  matching,
  total,
  inRange,
  onClearRange,
  subagents,
  subagentFilter,
  onSubagentFilterChange,
  onDownload,
  onShowKeys,
}: {
  /** The search field, which `/` focuses. */
  searchRef: RefObject<HTMLInputElement>;
  /** The account has keys pressed alone on, so `/` and `?` work. */
  singleKeys: boolean;
  query: string;
  onQueryChange: (value: string) => void;
  filter: StepFilter | null;
  counts: Record<StepFilter, number>;
  onFilterChange: (filter: StepFilter | null) => void;
  /** Steps the search and the chip keep. The rows shown as their context are not counted. */
  matching: number;
  total: number;
  /** Steps in the interval selected on the overview, or null without one. */
  inRange: number | null;
  onClearRange: () => void;
  subagents: readonly { value: string; label: string }[];
  subagentFilter: string;
  onSubagentFilterChange?: (value: string) => void;
  onDownload: () => void;
  onShowKeys: () => void;
}) {
  const t = useT();
  return (
    <div className="trajectory-toolbar">
      <div className="flex flex-wrap items-center gap-2">
        <StepFilterChips filter={filter} counts={counts} onChange={onFilterChange} />
        <input
          ref={searchRef}
          type="search"
          aria-keyshortcuts={singleKeys ? '/' : undefined}
          value={query}
          onChange={(event) => onQueryChange(event.target.value)}
          placeholder={t('trajectory.search')}
          aria-label={t('trajectory.search')}
          className="ui-input min-w-36 flex-1"
        />
        {subagents.length > 0 && onSubagentFilterChange ? (
          <Select
            value={subagentFilter}
            onValueChange={onSubagentFilterChange}
            aria-label={t('trajectory.source')}
            className="ui-input min-w-0 max-w-full shrink px-2 py-1.5 text-[12px] sm:max-w-64"
            options={[
              { value: '', label: t('trajectory.allAgents') },
              ...subagents.map(({ value, label }) => ({ value, label })),
            ]}
          />
        ) : null}
        {inRange !== null ? (
          <button type="button" onClick={onClearRange} className={BUTTON}>
            {t('trajectory.inRange', { count: inRange, total })}
          </button>
        ) : matching !== total ? (
          <span className="shrink-0 text-[12px] tabular-nums text-gray-500 dark:text-gray-400">
            {t('trajectory.matching', { count: matching, total })}
          </span>
        ) : null}
        <button
          type="button"
          onClick={onDownload}
          title={t('trajectory.downloadLogTitle')}
          className={BUTTON}
        >
          <DownloadIcon />
          <span className="trajectory-toolbar-word">{t('taskActions.downloadLog')}</span>
        </button>
        <ShowKeysButton singleKeys={singleKeys} onShowKeys={onShowKeys} />
      </div>
    </div>
  );
}
