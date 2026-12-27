'use client';

// What a conversation's own agent read, wrote, edited, searched and viewed, from the tool calls the
// platform recorded. A number says what it is: recorded operations, recorded line churn (not the
// workspace's Git diff), the scan's window (never all history). A delta the record did not carry is
// a dash, never a zero.

import { useRef, useState } from 'react';
import { useLocale } from '@/components/providers';
import { FilterChip } from '@/components/ui/FilterChip';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import {
  FILE_ACTIVITY_FILTERS,
  FILE_ACTIVITY_SORTS,
  getAgentFileActivity,
  type FileActivityApi,
  type FileActivityFilter,
  type FileActivitySort,
} from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { usePoll } from '@/lib/usePoll';
import { useSearchText } from '@/lib/useSearchText';
import type { OpenPoint, OpenTurn } from './ContextSections';
import { FileReadError, FileRow } from './FileActivityRows';
import { DashCard } from './dashboard/DashCard';
import { FILTER_LABEL, SORT_LABEL } from './fileActivityPresent';
import { usePagedRead } from './usePagedRead';
import { CHANGE_INK } from '@/components/features/agents/changeInks';
import { SearchField } from '@/components/ui/SearchField';
import { compactCount } from '@/lib/metricFormat';
import { ShowMore } from '@/components/ui/ShowMore';

const PAGE = 25;
/** How often a shown section re-reads while its conversation has a running turn. */
const ACTIVE_REFRESH_MS = 60_000;

interface Query {
  sort: FileActivitySort;
  filter: FileActivityFilter;
  q: string;
}

const DEFAULT_QUERY: Query = { sort: 'active', filter: 'all', q: '' };

export function FileActivity({
  jobId,
  onOpenPoint,
  onOpenTurn,
  revision,
  active,
}: {
  jobId: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
  /** Changes when the conversation's recorded history does; the section then reads again. */
  revision: string;
  active: boolean;
}) {
  const { t } = useLocale();
  const [query, setQuery] = useState<Query>(DEFAULT_QUERY);
  const [typed, setTyped] = useSearchText(query.q, (words) =>
    setQuery((q) => ({ ...q, q: words })),
  );
  const [refreshes, setRefreshes] = useState(0);
  usePoll(() => setRefreshes((count) => count + 1), active ? ACTIVE_REFRESH_MS : null);
  const readRevision = `${jobId}:${revision}:${refreshes}`;
  const list = usePagedRead<FileActivityApi>(
    [query.sort, query.filter, query.q].join('\u0000'),
    readRevision,
    (cursor, signal) => getAgentFileActivity(jobId, { ...query, limit: PAGE, cursor }, signal),
  );
  const view = list.pages[0] ?? null;
  const count = (filter: FileActivityFilter) => view?.filter_counts[filter] ?? 0;
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set());

  const toggle = (path: string) =>
    setExpanded((open) => {
      const next = new Set(open);
      if (!next.delete(path)) next.add(path);
      return next;
    });
  return (
    <DashCard
      region
      title={t('files.title')}
      notes={[
        { text: t('files.churnTip') },
        { text: t('files.churnUnknownTip') },
        { text: t('files.unattributedTip') },
        ...(view?.totals.incomplete_changes ? [{ text: t('files.incompleteTip') }] : []),
        {
          text: view
            ? `${coverageDetail(view, t)} ${t('files.coverage.notGit')}`
            : t('files.coverage.notGit'),
        },
      ]}
      aside={view ? <Headline view={view} /> : null}
    >
      <div role="group" aria-label={t('files.filter')} className="flex flex-wrap gap-1">
        {FILE_ACTIVITY_FILTERS.map((filter) => (
          <FilterChip
            key={filter}
            pressed={query.filter === filter}
            count={count(filter).toLocaleString('en-US')}
            onClick={() => setQuery((q) => ({ ...q, filter }))}
          >
            {t(FILTER_LABEL[filter])}
          </FilterChip>
        ))}
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <SearchField
          size="sm"
          value={typed}
          onChange={setTyped}
          label={t('files.searchPlaceholder')}
          className="flex-1 basis-[calc(100%-0.5rem)] sm:basis-0"
        />
        <SegmentedControl
          kind="pressed"
          size="sm"
          label={t('files.sort')}
          items={FILE_ACTIVITY_SORTS.map((sort) => ({ value: sort, label: t(SORT_LABEL[sort]) }))}
          value={query.sort}
          onChange={(sort) => setQuery((q) => ({ ...q, sort }))}
        />
        <span className="sr-only" aria-live="polite">
          {t('files.filtered', { count: count(query.filter), total: count('all') })}
        </span>
      </div>
      <div className="mt-2 overflow-hidden rounded-lg border border-border [&>:first-child]:border-t-0">
        <FileList
          list={list}
          narrowed={query.q !== '' || query.filter !== 'all'}
          expanded={expanded}
          onToggle={toggle}
          jobId={jobId}
          nowMs={view ? Date.parse(view.generated_at) : Date.now()}
          revision={readRevision}
          onOpenPoint={onOpenPoint}
          onOpenTurn={onOpenTurn}
        />
        {view ? <Coverage view={view} /> : null}
      </div>
    </DashCard>
  );
}

/** The bounded, internally scrolling list, with its empty, error and more states. */
function FileList({
  list,
  narrowed,
  expanded,
  onToggle,
  ...row
}: {
  list: ReturnType<typeof usePagedRead<FileActivityApi>>;
  /** A search or a filter is on. */
  narrowed: boolean;
  expanded: ReadonlySet<string>;
  onToggle: (path: string) => void;
  jobId: string;
  nowMs: number;
  revision: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t } = useLocale();
  const rows = useRef<HTMLUListElement>(null);
  const { pages, error, loading, moreError, hasMore, loadingMore, retry, loadMore } = list;
  const failed = error ? <FileReadError onRetry={retry} /> : null;
  if (failed && pages.length === 0) return failed;
  if (loading) {
    return (
      <p className="border-t border-border px-3 py-2 text-xs text-muted">{t('common.loading')}</p>
    );
  }
  const files = pages.flatMap((page) => page.files);
  if (files.length === 0) {
    return (
      <>
        {failed}
        <p className="border-t border-border px-3 py-2 text-xs text-secondary">
          {t(narrowed ? 'files.noneMatching' : 'files.none')}
        </p>
      </>
    );
  }
  return (
    <>
      {failed}
      <ul
        ref={rows}
        aria-label={t('files.title')}
        className="flex max-h-80 flex-col gap-0.5 overflow-y-auto border-t border-border p-1 text-xs"
      >
        {files.map((file) => (
          <FileRow
            key={file.path}
            row={file}
            open={expanded.has(file.path)}
            onToggle={() => onToggle(file.path)}
            {...row}
          />
        ))}
        {hasMore ? (
          <li className="sticky bottom-0 flex shrink-0 items-center justify-center gap-2 bg-surface-raised/95 px-2 py-1 backdrop-blur">
            {moreError ? (
              <span className="text-[12px] text-secondary">{t('files.moreError')}</span>
            ) : null}
            <ShowMore
              look="button"
              busy={loadingMore}
              list={rows}
              onClick={() => void loadMore()}
              className="ui-button-compact"
            >
              {t(loadingMore ? 'files.loadingMore' : moreError ? 'common.retry' : 'files.loadMore')}
            </ShowMore>
          </li>
        ) : null}
      </ul>
    </>
  );
}

function Headline({ view }: { view: FileActivityApi }) {
  const { t } = useLocale();
  const totals = view.totals;
  const partial = totals.added_unknown_files > 0 || totals.removed_unknown_files > 0;
  const unattributed = totals.unknown_path_operations + totals.search_unknown_scope;
  return (
    <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-[12px] text-muted">
      <span className="tabular-nums text-foreground">
        {t(totals.files === 1 ? 'files.filesCountOne' : 'files.filesCount', {
          count: totals.files,
        })}
      </span>
      <span
        className="tabular-nums"
        title={partial ? t('files.churnUnknownTip') : t('files.churnTip')}
      >
        <span className={CHANGE_INK.added}>+{compactCount(totals.added)}</span>{' '}
        <span className={CHANGE_INK.deleted}>−{compactCount(totals.removed)}</span>
        {partial ? ` ${t('files.churnPartial')}` : null}
      </span>
      {totals.incomplete_changes > 0 ? (
        <span className="text-status-warning" title={t('files.incompleteTip')}>
          {t('files.incomplete')}
        </span>
      ) : null}
      {unattributed > 0 ? (
        <span title={t('files.unattributedTip')}>
          {t('files.unattributed', { count: compactCount(unattributed) })}
        </span>
      ) : null}
    </p>
  );
}

function coverageDetail(view: FileActivityApi, t: Translator): string {
  const { events_scanned: events, turns, attempts } = view.coverage;
  return t('files.coverage.detail', {
    events: compactCount(events),
    turns: compactCount(turns),
    attempts: compactCount(attempts),
  });
}

function Coverage({ view }: { view: FileActivityApi }) {
  const { t } = useLocale();
  const coverage = view.coverage;
  const detail = coverageDetail(view, t);
  return (
    <p className="flex flex-wrap items-center gap-x-2 border-t border-border px-3 py-1 text-[12px] text-muted">
      {coverage.events_capped ? (
        <span className="text-status-warning">{t('files.coverage.cappedShort')}</span>
      ) : null}
      <span title={`${detail} ${t('files.coverage.notGit')}`}>
        {t('files.coverage.short', { events: compactCount(coverage.events_scanned) })}
      </span>
    </p>
  );
}
