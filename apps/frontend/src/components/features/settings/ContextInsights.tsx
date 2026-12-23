'use client';

// Every conversation with turns in the selected range, compared by its context profile. Filters
// narrow the whole range on the server; the heatmap, project groups and composition come with the
// first page and cover every matching conversation.

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocale } from '@/components/providers';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Select } from '@/components/ui/Select';
import {
  CONTEXT_SORTS,
  getContextInsights,
  type ContextInsightsFilters,
  type ContextInsightsPage,
  type ContextSort,
  type ConversationContext,
  type UsageRangePreset,
} from '@/lib/api/ownerUsage';
import type { TranslationKey } from '@/lib/i18n/translate';
import { pollWhileVisible } from '@/lib/visiblePolling';
import { contextHref, contextBar } from '../agents/context/contextPresent';
import { ContextActivityHeatmap, HeatmapFrame } from './ContextActivityHeatmap';
import { Bar, ContextCompositionChart } from './ContextCompositionChart';
import { ContextInsightsFilterBar, ContextProjectGroups } from './ContextInsightsFilters';
import { NO_FILTERS, hasFilters, recordedSlices } from './contextInsightsPresent';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';
import { INSIGHTS_PAGE, usageInsights } from './usageReads';
import { Badge } from '@/components/ui/Badge';
import { CompositionOutline } from './UsageOutlines';
import {
  FOOTNOTE,
  LIST_ROW,
  LoadError,
  MORE_ROW,
  RangeNote,
  errorKey,
  useFocusAdded,
} from './UsageParts';
import { Stat, StatStrip } from '@/components/ui/StatStrip';
import { cachedShare, compactCount, formatShare, relativeTime } from './usagePresent';
import '@/lib/i18n/dictionaries/contextParity';
import '@/lib/i18n/dictionaries/contextRequest';
import '@/lib/i18n/dictionaries/contextDashboard';

/** How soon to ask again while runs are still being read. */
export const PROFILING_RETRY_MS = 2_500;
const MAX_PAGE = 50;

const SORT_LABEL: Record<ContextSort, TranslationKey> = {
  recent: 'contextInsights.sort.recent',
  peak: 'contextInsights.sort.peak',
  compactions: 'contextInsights.sort.compactions',
  requests: 'contextInsights.sort.requests',
};

interface InsightsQuery {
  account: string | undefined;
  range: UsageRangePreset;
  sort: ContextSort;
  filters: ContextInsightsFilters;
}

/** The first page, and with it as many rows as `shown`, so a repeated read keeps what is shown. */
async function readShown({ account, ...query }: InsightsQuery, shown: number, signal: AbortSignal) {
  // Only the section as it opens is kept for the next visit.
  const opening = query.sort === 'recent' && !hasFilters(query.filters) && shown <= INSIGHTS_PAGE;
  const limit = Math.min(MAX_PAGE, Math.max(INSIGHTS_PAGE, shown));
  const first = await (opening
    ? usageInsights.read(account, query.range)
    : getContextInsights({ ...query, limit, signal }));
  let rows = first.conversations;
  let cursor = first.next_cursor;
  while (cursor && shown > MAX_PAGE && rows.length < shown && !signal.aborted) {
    const left = Math.min(MAX_PAGE, shown - rows.length);
    const next = await getContextInsights({ ...query, cursor, limit: left, signal });
    rows = [...rows, ...next.conversations];
    cursor = next.next_cursor;
  }
  return { first, rows, cursor };
}

/** The first page for a range, sort and filters, later pages on request, and a retry. */
function useInsights(range: UsageRangePreset, sort: ContextSort, filters: ContextInsightsFilters) {
  const account = useSignedInAccount();
  const [page, setPage] = useState<ContextInsightsPage | null>(() =>
    usageInsights.last(account, range),
  );
  const [rows, setRows] = useState<ConversationContext[]>(page?.conversations ?? []);
  const [cursor, setCursor] = useState<string | null>(page?.next_cursor ?? null);
  const [error, setError] = useState<TranslationKey | null>(null);
  const [loading, setLoading] = useState(page === null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const latest = useRef(0);
  const shown = useRef(rows.length);
  /** Whether what is on screen is the last visit's, which this one reads again behind it. */
  const opened = useRef(page !== null);
  /** That read, until it ends. */
  const behind = useRef(0);

  const show = useCallback((read: Awaited<ReturnType<typeof readShown>>) => {
    shown.current = read.rows.length;
    setPage(read.first);
    setRows(read.rows);
    setCursor(read.cursor);
    setError(null);
  }, []);

  // Another ranking starts from its first page.
  useEffect(
    () => () => {
      shown.current = 0;
    },
    [account, range, sort, filters],
  );

  useEffect(() => {
    const controller = new AbortController();
    const request = ++latest.current;
    setLoading(!opened.current);
    behind.current = opened.current ? request : 0;
    opened.current = false;
    readShown({ account, range, sort, filters }, shown.current, controller.signal)
      .then(
        (read) => {
          if (request === latest.current) show(read);
        },
        (cause: unknown) => {
          if (!controller.signal.aborted && request === latest.current) setError(errorKey(cause));
        },
      )
      .finally(() => {
        if (request === latest.current) setLoading(false);
        if (request === behind.current) behind.current = 0;
      });
    return () => controller.abort();
  }, [account, range, sort, filters, attempt, show]);

  // Ask again while the ranking is incomplete; a later read profiles more runs. A read the owner
  // asked for goes first: the poll stops for it, and starts again once it has answered.
  const incomplete = page !== null && !page.profiling.complete && !error;
  const polling = incomplete && !loading && !loadingMore;
  useEffect(() => {
    if (!polling) return undefined;
    return pollWhileVisible(async (signal) => {
      try {
        const read = await readShown({ account, range, sort, filters }, shown.current, signal);
        if (!signal.aborted) show(read);
      } catch (cause) {
        if (!signal.aborted) setError(errorKey(cause));
      }
      return PROFILING_RETRY_MS;
    }, PROFILING_RETRY_MS);
  }, [polling, account, range, sort, filters, show]);

  /** Reads the next page; once the last is read, returns its first row. */
  const showMore = async (): Promise<string | undefined> => {
    if (!cursor || loadingMore) return undefined;
    setLoadingMore(true);
    // The next page follows on from the rows on screen, so a first page still being read behind
    // them no longer replaces them. The next visit opens with it.
    if (behind.current) latest.current += 1;
    behind.current = 0;
    const request = latest.current;
    try {
      const next = await getContextInsights({
        range,
        sort,
        filters,
        cursor,
        limit: INSIGHTS_PAGE,
      });
      if (request !== latest.current) return undefined;
      shown.current += next.conversations.length;
      setRows((current) => [...current, ...next.conversations]);
      setCursor(next.next_cursor);
      return next.next_cursor ? undefined : next.conversations[0]?.thread_id;
    } catch (cause) {
      if (request === latest.current) setError(errorKey(cause));
      return undefined;
    } finally {
      setLoadingMore(false);
    }
  };
  const retry = () => setAttempt((value) => value + 1);
  return { page, rows, cursor, error, loading, loadingMore, showMore, retry };
}

/**
 * A day belongs to the range it was picked from: it is dropped while rendering a new range, so no
 * read pairs the two.
 */
function useFilters(range: UsageRangePreset) {
  const [filters, setFilters] = useState<ContextInsightsFilters>(NO_FILTERS);
  const [dayRange, setDayRange] = useState(range);
  if (dayRange !== range) {
    setDayRange(range);
    if (filters.day) setFilters({ ...filters, day: null });
  }
  return [filters, setFilters] as const;
}

export function ContextInsights({ range }: { range: UsageRangePreset }) {
  const { t } = useLocale();
  const [sort, setSort] = useState<ContextSort>('recent');
  const [filters, setFilters] = useFilters(range);
  const [grouped, setGrouped] = useState(false);
  const { page, rows, cursor, error, loading, loadingMore, showMore, retry } = useInsights(
    range,
    sort,
    filters,
  );
  // Nothing has answered or failed yet.
  const first = !page && !error;
  // Only the first page is kept as `page`; later pages add rows, not charts.
  const projects = page?.projects ?? [];
  const nowMs = page ? Date.parse(page.generated_at) : 0;
  const controls = (
    <Select
      id="settings-context-sort"
      value={sort}
      onValueChange={setSort}
      aria-label={t('contextInsights.sort')}
      className="ui-input min-h-8 w-full text-[13px] sm:w-40 [@media(pointer:coarse)]:min-h-11"
      options={CONTEXT_SORTS.map((value) => ({ value, label: t(SORT_LABEL[value]) }))}
    />
  );
  return (
    <SettingsSection
      id="settings-context-insights"
      title={t('contextInsights.title')}
      description={t('contextInsights.description')}
    >
      <ContextInsightsFilterBar
        sort={controls}
        filters={filters}
        projects={projects}
        grouped={grouped}
        matching={page && hasFilters(filters) ? page.summary.conversations : null}
        onChange={setFilters}
        onGroupedChange={setGrouped}
      />
      <SettingsGroup>
        {error ? <LoadError error={error} onRetry={retry} /> : null}
        <InsightsTiles page={page} loading={loading} />
        {page?.activity ? (
          <ContextActivityHeatmap
            // It draws whole days, so a later read of the same range changes only its cells.
            key={`${page.period.since.slice(0, 10)}:${page.period.until.slice(0, 10)}`}
            since={page.period.since}
            until={page.period.until}
            activity={page.activity}
            selected={filters.day}
            onSelect={(day) => setFilters((current) => ({ ...current, day }))}
          />
        ) : null}
        {page?.composition ? <ContextCompositionChart composition={page.composition} /> : null}
        {first ? (
          <>
            <HeatmapFrame />
            <CompositionOutline />
          </>
        ) : null}
        {page && rows.length === 0 && !loading ? (
          <SettingsRow description={t('contextInsights.empty')} />
        ) : null}
        {grouped ? (
          <ContextProjectGroups
            projects={projects}
            onOpen={(project) => {
              setGrouped(false);
              setFilters((current) => ({
                ...current,
                repo: project.repo,
                temporary: project.repo === null,
              }));
            }}
          />
        ) : (
          <ConversationList
            rows={rows}
            nowMs={nowMs}
            more={cursor !== null}
            loadingMore={loadingMore}
            onMore={showMore}
          />
        )}
      </SettingsGroup>
      {/* Under a list whose length is not known until then. */}
      {first ? null : (
        <div className="mt-3 space-y-1">
          <RangeNote period={page?.period} bars={false} />
          <InsightsNotes page={page} />
          <p className={FOOTNOTE}>{t('contextInsights.semantics')}</p>
        </div>
      )}
    </SettingsSection>
  );
}

function ConversationList({
  rows,
  nowMs,
  more,
  loadingMore,
  onMore,
}: {
  rows: ConversationContext[];
  nowMs: number;
  more: boolean;
  loadingMore: boolean;
  /** Reads the next page; once the last is read, returns its first row. */
  onMore: () => Promise<string | undefined>;
}) {
  const { t } = useLocale();
  const rowList = useRef<HTMLUListElement>(null);
  const focusAdded = useFocusAdded(rowList);
  const widest = Math.max(0, ...rows.map((row) => row.peak_prompt_tokens ?? 0));
  return (
    <>
      {rows.length > 0 ? (
        <>
          <ColumnHeads />
          <ul ref={rowList} className="divide-y divide-border">
            {rows.map((row) => (
              <ConversationRow key={row.thread_id} row={row} widest={widest} nowMs={nowMs} />
            ))}
          </ul>
        </>
      ) : null}
      {more ? (
        <button
          type="button"
          onClick={() => void onMore().then((first) => focusAdded(first ?? null))}
          aria-disabled={loadingMore}
          className={MORE_ROW}
        >
          {t(loadingMore ? 'settings.usage.loadingMore' : 'contextInsights.showMore')}
        </button>
      ) : null}
    </>
  );
}

/** Totals over every conversation in the range, not only the rows shown. */
function InsightsTiles({ page, loading }: { page: ContextInsightsPage | null; loading: boolean }) {
  const { t, locale } = useLocale();
  const summary = page?.summary;
  const count = (value: number | undefined) =>
    value === undefined ? '—' : value.toLocaleString(locale);
  let observed: string | undefined;
  let subagents: string | undefined;
  // With a dash until it is read, so that the row has its height.
  if (summary || loading) {
    observed = t('contextInsights.conversationsObserved', {
      count: count(summary?.conversations_observed),
    });
  }
  if (summary && summary.subagent_requests > 0) {
    subagents = t('contextInsights.requestsSubagent', { count: count(summary.subagent_requests) });
  }
  // Requests were made, and none of them had its size reported.
  const unsized = Boolean(summary?.main_requests) && summary?.peak_prompt_tokens === null;
  return (
    <StatStrip framed busy={loading}>
      <Stat
        label={t('contextInsights.conversations')}
        value={count(summary?.conversations)}
        note={observed}
      />
      <Stat
        label={t('contextInsights.requests')}
        value={count(summary?.main_requests)}
        note={subagents}
      />
      <Stat
        label={t('contextInsights.compactions')}
        value={count(summary?.compactions)}
        note={t('contextInsights.compactionsDetail')}
      />
      <Stat
        label={t('contextInsights.peak')}
        value={unsized ? t('context.sizeNotReported') : compactCount(summary?.peak_prompt_tokens)}
        words={unsized}
        note={t('contextInsights.peakDetail')}
      />
    </StatStrip>
  );
}

/** Under the group: whether the ranking is complete, and what is left out. */
function InsightsNotes({ page }: { page: ContextInsightsPage | null }) {
  const { t, locale } = useLocale();
  if (!page) return null;
  const { profiling, summary } = page;
  const pendingKey = profiling.pending_capped
    ? 'contextInsights.pendingCapped'
    : 'contextInsights.pending';
  return (
    <>
      {profiling.complete ? null : (
        <p role="status" className={FOOTNOTE}>
          {t(pendingKey, { count: profiling.pending_attempts.toLocaleString(locale) })}
        </p>
      )}
      {summary.deleted_conversation_runs > 0 ? (
        <p className={FOOTNOTE}>
          {t('contextInsights.deleted', {
            count: summary.deleted_conversation_runs.toLocaleString(locale),
          })}
        </p>
      ) : null}
    </>
  );
}

/** The largest and the latest request on the window. The provider may have reported no size. */
function RequestSizes({ row, widest }: { row: ConversationContext; widest: number }) {
  const { t } = useLocale();
  const { peak_prompt_tokens: peak, latest_prompt_tokens: latest } = row;
  const window = row.context_window ? compactCount(row.context_window) : null;
  if (peak === null) {
    if (row.main_requests === 0) {
      return <p className="text-[13px] text-muted">{t('contextInsights.notObserved')}</p>;
    }
    return (
      <>
        <p className="text-foreground">{t('context.sizeNotReported')}</p>
        <p className="mt-0.5 text-[13px] text-muted">
          {window
            ? t('context.reportedWindow', { window })
            : t('contextInsights.windowNotReported')}
        </p>
      </>
    );
  }
  const bar = contextBar(peak, latest, row.context_window, widest);
  return (
    <>
      <p className="tabular-nums text-foreground">
        {compactCount(peak)} ·{' '}
        {latest === null ? t('dashboard.tokens.notReported') : compactCount(latest)}
      </p>
      <div
        aria-hidden="true"
        className="relative mt-1 h-1.5 overflow-hidden rounded-full bg-surface-hover"
      >
        <span
          className="absolute inset-y-0 left-0 rounded-full bg-accent/40"
          style={{ width: `${bar.peak * 100}%` }}
        />
        {bar.latest !== null ? (
          <span
            className="absolute inset-y-0 w-0.5 bg-accent"
            style={{ left: `calc(${bar.latest * 100}% - 1px)` }}
          />
        ) : null}
      </div>
      <p className="mt-0.5 text-[13px] text-muted">
        {window
          ? t('contextInsights.ofWindow', { window })
          : t('contextInsights.windowNotReported')}
      </p>
    </>
  );
}

function ConversationRow({
  row,
  widest,
  nowMs,
}: {
  row: ConversationContext;
  widest: number;
  nowMs: number;
}) {
  const { t, locale } = useLocale();
  const usage = row.usage;
  const title = row.title || t('settings.usage.untitled');
  // Without an observation, both counts are unknown, not zero.
  const observed = row.peak_prompt_tokens !== null || row.compactions > 0 || row.main_requests > 0;
  return (
    <li
      tabIndex={-1}
      data-row={row.thread_id}
      className={`grid gap-2 text-sm leading-5 ${LIST_ROW} ${ROW_GRID}`}
    >
      <div className="min-w-0">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <Link
            href={contextHref(row.latest_job_id)}
            title={title}
            className="ui-focus-ring min-w-0 truncate rounded text-foreground hover:underline"
          >
            {title}
          </Link>
          {row.archived ? <Badge>{t('settings.usage.archived')}</Badge> : null}
        </div>
        <p className="mt-0.5 truncate text-[13px] text-secondary">
          {[row.repo, row.runtimes.join(', '), row.models.join(', ')].filter(Boolean).join(' · ')}
        </p>
        <p className="text-[13px] text-muted">
          {t('contextInsights.turns', { count: row.turns.toLocaleString(locale) })} ·{' '}
          {t('contextInsights.lastTurn', { when: relativeTime(row.last_turn_at, nowMs, locale) })}
        </p>
        <RowComposition row={row} />
      </div>
      <div className="min-w-0">
        <RequestSizes row={row} widest={widest} />
        {row.attempts_profiled < row.attempts ? (
          <p className="text-[13px] text-secondary">
            {t('contextInsights.partlyProfiled', {
              profiled: row.attempts_profiled.toLocaleString(locale),
              attempts: row.attempts.toLocaleString(locale),
            })}
          </p>
        ) : null}
      </div>
      <RowFigure
        label={t('contextInsights.col.compactions')}
        value={observed ? row.compactions.toLocaleString(locale) : '—'}
      />
      <RowFigure
        label={t('contextInsights.col.requests')}
        value={observed ? row.main_requests.toLocaleString(locale) : '—'}
      />
      <RowFigure
        label={t('contextInsights.col.cache')}
        value={formatShare(usage ? cachedShare(usage) : null)}
      />
    </li>
  );
}

function RowComposition({ row }: { row: ConversationContext }) {
  const { t } = useLocale();
  const composition = row.composition;
  if (!composition || composition.recorded.total_tokens === 0) return null;
  const label = t('contextInsights.row.recorded', {
    tokens: compactCount(composition.recorded.total_tokens),
  });
  return (
    <div className="mt-1 flex items-center gap-2" title={label}>
      <div className="w-24 shrink-0">
        <Bar parts={recordedSlices(composition)} label={label} />
      </div>
      <span className="mt-2 text-[12px] tabular-nums text-muted">{label}</span>
    </div>
  );
}

// Each row is a grid of its own, so the columns of numbers have fixed widths,
// as wide as their names; the task takes the rest.
const ROW_GRID =
  'lg:grid-cols-[minmax(0,1fr)_9rem_5.25rem_3.75rem_3.75rem] lg:items-center lg:gap-3';

/** The list's column names, on screens wide enough to lay it out as columns. */
function ColumnHeads() {
  const { t } = useLocale();
  const heads: TranslationKey[] = [
    'contextInsights.col.conversation',
    'contextInsights.col.context',
    'contextInsights.col.compactions',
    'contextInsights.col.requests',
    'contextInsights.col.cache',
  ];
  return (
    <div
      aria-hidden="true"
      className={`hidden bg-surface px-4 py-2 text-[13px] leading-5 text-secondary lg:grid ${ROW_GRID}`}
    >
      {heads.map((key, index) => (
        <span key={key} className={index > 1 ? 'text-right' : ''}>
          {t(key)}
        </span>
      ))}
    </div>
  );
}

function RowFigure({ label, value }: { label: string; value: string }) {
  return (
    <p className="flex items-baseline justify-between gap-2 text-[13px] lg:block lg:text-right">
      <span className="text-secondary lg:hidden">{label}</span>
      <span className="tabular-nums text-sm text-foreground">{value}</span>
    </p>
  );
}
