'use client';

// What a conversation's own agent read, wrote, edited, searched and viewed, from the tool calls the
// platform recorded. A number says what it is: recorded operations, recorded line churn (not the
// workspace's Git diff), the scan's window (never all history). A delta the record did not carry is
// a dash, never a zero.

import { useEffect, useState } from 'react';
import { useLocale } from '@/components/providers';
import {
  FILE_ACTIVITY_FILTERS,
  FILE_ACTIVITY_SORTS,
  getAgentFileActivity,
  type FileActivityApi,
  type FileActivityFilter,
  type FileActivitySort,
} from '@/lib/api/agents';
import { compactCount } from '@/components/features/settings/usagePresent';
import type { Translator } from '@/lib/i18n/translate';
import { CardInfo } from './CardInfo';
import type { OpenPoint, OpenTurn } from './ContextSections';
import { FileRow } from './FileActivityRows';
import { FilterChip } from './FilterChip';
import { FILTER_LABEL, SORT_LABEL } from './fileActivityPresent';
import { usePagedRead } from './usePagedRead';
import { CHANGE_INK } from '@/components/features/agents/changeInks';

const PAGE = 25;
const FILE_SEARCH_DEBOUNCE_MS = 250;
/** How often a shown section re-reads while its conversation has a running turn. */
const ACTIVE_REFRESH_MS = 60_000;

interface Query {
  sort: FileActivitySort;
  filter: FileActivityFilter;
  q: string;
}

const DEFAULT_QUERY: Query = { sort: 'active', filter: 'all', q: '' };

/** Advances once a minute while a turn runs; a tick due while the page is hidden waits for it. */
function useRefreshTick(active: boolean): number {
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!active) return undefined;
    let pending = false;
    const bump = () => {
      pending = document.visibilityState !== 'visible';
      if (!pending) setTick((value) => value + 1);
    };
    const onVisible = () => {
      if (pending) bump();
    };
    const timer = window.setInterval(bump, ACTIVE_REFRESH_MS);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [active]);
  return tick;
}

export function FileActivity({
  jobId,
  conversationKey,
  onOpenPoint,
  onOpenTurn,
  revision,
  active,
}: {
  jobId: string;
  conversationKey: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
  /** Changes when the conversation's recorded history does; the section then reads again. */
  revision: string;
  active: boolean;
}) {
  const { t } = useLocale();
  const [query, setQuery] = useState<Query>(DEFAULT_QUERY);
  const [typed, setTyped] = useState('');
  useEffect(() => {
    if (typed === query.q) return undefined;
    const timer = window.setTimeout(
      () => setQuery((q) => ({ ...q, q: typed })),
      FILE_SEARCH_DEBOUNCE_MS,
    );
    return () => window.clearTimeout(timer);
  }, [typed, query.q]);
  const readRevision = `${jobId}:${revision}:${useRefreshTick(active)}`;
  const list = usePagedRead<FileActivityApi>(
    [conversationKey, query.sort, query.filter, query.q].join('\u0000'),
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
    <section className="mt-6" aria-labelledby="file-activity-title">
      <div className="overflow-hidden rounded-xl border border-border bg-surface-raised">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 pt-2.5">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1">
            <h3 id="file-activity-title" className="text-sm font-semibold text-foreground">
              {t('files.title')}
            </h3>
            <CardInfo
              card={t('files.title')}
              notes={[
                { text: t('files.churnTip') },
                { text: t('files.churnUnknownTip') },
                { text: t('files.unattributedTip') },
                {
                  text: view
                    ? `${coverageDetail(view, t)} ${t('files.coverage.notGit')}`
                    : t('files.coverage.notGit'),
                },
              ]}
            />
            {view ? <Headline view={view} /> : null}
          </div>
          <div
            role="group"
            aria-label={t('files.filter')}
            className="flex flex-wrap items-center gap-1"
          >
            {FILE_ACTIVITY_FILTERS.map((filter) => (
              <FilterChip
                key={filter}
                active={query.filter === filter}
                onClick={() => setQuery((q) => ({ ...q, filter }))}
              >
                {t(FILTER_LABEL[filter])}
                <span className="text-[12px]">{count(filter).toLocaleString('en-US')}</span>
              </FilterChip>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 px-3 pt-2 pb-2">
          <input
            type="search"
            value={typed}
            onChange={(event) => setTyped(event.target.value)}
            placeholder={t('files.searchPlaceholder')}
            aria-label={t('files.searchPlaceholder')}
            className="ui-focus-ring h-7 min-w-0 flex-1 basis-[calc(100%-0.5rem)] rounded-md border border-border bg-surface px-2 text-[12px] text-foreground placeholder:text-muted sm:basis-0"
          />
          <div
            role="group"
            aria-label={t('files.sort')}
            className="flex max-w-full flex-wrap items-center rounded-md border border-border p-0.5"
          >
            {FILE_ACTIVITY_SORTS.map((sort) => (
              <button
                key={sort}
                type="button"
                aria-pressed={query.sort === sort}
                onClick={() => setQuery((q) => ({ ...q, sort }))}
                className={`ui-focus-ring whitespace-nowrap rounded px-1.5 py-0.5 text-[12px] ${
                  query.sort === sort
                    ? 'bg-surface font-medium text-foreground shadow-subtle'
                    : 'text-secondary hover:bg-surface-hover'
                }`}
              >
                {t(SORT_LABEL[sort])}
              </button>
            ))}
          </div>
          <span className="sr-only" aria-live="polite">
            {t('files.filtered', { count: count(query.filter), total: count('all') })}
          </span>
        </div>
        <FileList
          list={list}
          narrowed={query.q !== '' || query.filter !== 'all'}
          expanded={expanded}
          onToggle={toggle}
          jobId={jobId}
          conversationKey={conversationKey}
          nowMs={view ? Date.parse(view.generated_at) : Date.now()}
          revision={readRevision}
          onOpenPoint={onOpenPoint}
          onOpenTurn={onOpenTurn}
        />
        {view ? <Coverage view={view} /> : null}
      </div>
    </section>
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
  conversationKey: string;
  nowMs: number;
  revision: string;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t } = useLocale();
  const { pages, error, loading, moreError, hasMore, loadingMore, retry, loadMore } = list;
  if (error) {
    return (
      <p className="flex flex-wrap items-center gap-2 border-t border-border px-3 py-2 text-xs text-secondary">
        {t('files.loadError')}
        <button
          type="button"
          onClick={retry}
          className="ui-button ui-button-ghost min-h-7 px-2 text-[12px] [@media(pointer:coarse)]:min-h-11"
        >
          {t('common.retry')}
        </button>
      </p>
    );
  }
  if (loading) {
    return (
      <p className="border-t border-border px-3 py-2 text-xs text-muted">{t('common.loading')}</p>
    );
  }
  const files = pages.flatMap((page) => page.files);
  if (files.length === 0) {
    return (
      <p className="border-t border-border px-3 py-2 text-xs text-secondary">
        {t(narrowed ? 'files.noneMatching' : 'files.none')}
      </p>
    );
  }
  return (
    <ul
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
          <button
            type="button"
            onClick={() => void loadMore()}
            disabled={loadingMore}
            className="ui-button ui-button-ghost min-h-7 px-2 text-[12px] [@media(pointer:coarse)]:min-h-11"
          >
            {t(loadingMore ? 'files.loadingMore' : moreError ? 'common.retry' : 'files.loadMore')}
          </button>
        </li>
      ) : null}
    </ul>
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
        {partial ? <span> ~</span> : null}
      </span>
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
