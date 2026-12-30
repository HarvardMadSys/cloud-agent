'use client';

// The one row between the overview and the step list.

import type { RefObject } from 'react';

import { useT } from '@/components/providers';
import { Select } from '@/components/ui/Select';
import { DownloadIcon } from '@/components/ui/icons';
import { SearchField } from '@/components/ui/SearchField';
import { Button } from '@/components/ui/Button';
import { ShowKeysButton, StepFilterChips } from './TrajectoryFilters';
import type { StepFilter } from './trajectoryNavigation';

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
  downloading,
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
  /** Steps the search and the chip keep, without the rows shown as their context. */
  matching: number;
  total: number;
  /** Steps in the interval selected on the overview, or null without one. */
  inRange: number | null;
  onClearRange: () => void;
  subagents: readonly { value: string; label: string }[];
  subagentFilter: string;
  onSubagentFilterChange?: (value: string) => void;
  onDownload: () => void;
  downloading: boolean;
  onShowKeys: () => void;
}) {
  const t = useT();
  return (
    <div className="trajectory-toolbar">
      <div className="flex flex-wrap items-center gap-2">
        <StepFilterChips filter={filter} counts={counts} onChange={onFilterChange} />
        <SearchField
          ref={searchRef}
          aria-keyshortcuts={singleKeys ? '/' : undefined}
          value={query}
          onChange={onQueryChange}
          label={t('trajectory.search')}
          className="min-w-36 flex-1"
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
          <Button look="ghost" size="sm" onClick={onClearRange} className="shrink-0">
            {t('trajectory.inRange', { count: inRange, total })}
          </Button>
        ) : matching !== total ? (
          <span className="shrink-0 text-[12px] tabular-nums text-muted">
            {t('trajectory.matching', { count: matching, total })}
          </span>
        ) : null}
        <Button
          look="ghost"
          size="sm"
          busy={downloading || undefined}
          onClick={onDownload}
          title={t('trajectory.downloadLogTitle')}
          className="shrink-0 [@media(pointer:coarse)]:min-w-11"
        >
          <DownloadIcon size={14} />
          <span className="trajectory-toolbar-word">
            {t(downloading ? 'taskActions.downloadingLog' : 'taskActions.downloadLog')}
          </span>
        </Button>
        <ShowKeysButton singleKeys={singleKeys} onShowKeys={onShowKeys} />
      </div>
    </div>
  );
}
