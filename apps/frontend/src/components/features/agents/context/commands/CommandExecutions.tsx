'use client';

// One conversation's commands: a summary, its programs, what stands out, and a searchable list. One
// read per (filter, sort, search, program) keeps the chips, counts and rows in agreement.

import { useEffect, useState } from 'react';
import { useLocale } from '@/components/providers';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { SearchField } from '@/components/ui/SearchField';
import type {
  CommandExecutionApi,
  CommandFilter,
  CommandSort,
  ThreadCommandsApi,
} from '@/lib/api/agents';
import { say, type Message, type TranslationKey } from '@/lib/i18n/translate';
import { RetryNotice } from '@/components/ui/RetryNotice';
import type { OpenPoint, OpenTurn } from '../ContextSections';
import { CardInfo } from '../CardInfo';
import { CommandRow } from './CommandRow';
import { Attention, Coverage, Programs, SummaryRail } from './CommandExecutionsRail';
import { COMMAND_FILTERS, COMMAND_SORTS, cutoffLabel } from './commandsPresent';
import { useCommandPages, type CommandQuery } from './useCommandPages';

const FILTER_LABEL: Record<CommandFilter, TranslationKey> = {
  all: 'executions.filter.all',
  failed: 'executions.filter.failed',
  slow: 'executions.filter.slow',
  background: 'executions.filter.background',
};

const SORT_LABEL: Record<CommandSort, TranslationKey> = {
  latest: 'executions.sort.latest',
  slowest: 'executions.sort.slowest',
};

const SEARCH_DEBOUNCE_MS = 250;

export function CommandExecutions({
  jobId,
  conversationKey,
  active,
  onOpenPoint,
  onOpenTurn,
}: {
  jobId: string;
  /** The conversation the data belongs to; a change drops what was loaded. */
  conversationKey: string;
  active: boolean;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t, locale } = useLocale();
  const [query, setQuery] = useState<CommandQuery>({
    filter: 'all',
    sort: 'latest',
    q: '',
    program: null,
  });
  const [text, setText] = useState('');
  const [programText, setProgramText] = useState('');
  // A narrow card keeps the rail collapsed so the command list stays primary.
  const [railOpen, setRailOpen] = useState(false);
  const update = (patch: Partial<CommandQuery>) =>
    setQuery((previous) => ({ ...previous, ...patch }));
  useEffect(() => {
    if (text === query.q) return undefined;
    const timer = window.setTimeout(
      () => setQuery((previous) => ({ ...previous, q: text })),
      SEARCH_DEBOUNCE_MS,
    );
    return () => window.clearTimeout(timer);
  }, [text, query.q]);
  const { pages, error, moreError, loading, more, showMore } = useCommandPages(
    jobId,
    conversationKey,
    query,
    active,
  );
  const page = pages[0] ?? null;
  const executions = dedupe(pages.flatMap((entry) => entry.executions));
  const cutoff = cutoffLabel(page?.slow_cutoff_ms ?? 10_000);
  const toggleProgram = (name: string) => update({ program: query.program === name ? null : name });

  return (
    <section className="mt-6 min-w-0">
      {/* One compact DSH-style card: a title row, a bounded body, and a list
          that scrolls inside the card rather than growing the page. */}
      <div className="ui-card flex max-h-[560px] min-w-0 flex-col overflow-hidden">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-border px-3 py-1.5">
          <h3 className="shrink-0 text-xs font-semibold text-foreground">
            {t('executions.title')}
          </h3>
          <CardInfo
            card={t('executions.title')}
            notes={[
              { text: t('executions.rail.summaryTip') },
              { term: t('executions.rail.failed'), text: t('executions.rail.failedTip') },
              { term: t('executions.rail.cumulative'), text: t('executions.rail.cumulativeTip') },
              {
                term: t('executions.filter.slow'),
                text: t('executions.filter.slowTip', { cutoff }),
              },
              { text: t('executions.duration.eventsTip') },
              { text: t('executions.rail.programsScope') },
              ...(page?.coverage.results_partial
                ? [{ text: t('executions.coveragePartial') }]
                : []),
            ]}
          />
          <div
            className="flex min-w-0 flex-wrap items-center gap-1"
            role="group"
            aria-label={t('executions.filter')}
          >
            {COMMAND_FILTERS.map((filter) => (
              <Chip
                key={filter}
                active={query.filter === filter}
                title={filter === 'slow' ? t('executions.filter.slowTip', { cutoff }) : undefined}
                onClick={() => update({ filter })}
              >
                {t(FILTER_LABEL[filter])}
                {page ? (
                  <b className="ml-1 font-semibold tabular-nums">
                    {page.counts[filter].toLocaleString(locale)}
                  </b>
                ) : null}
              </Chip>
            ))}
          </div>
          <button
            type="button"
            aria-expanded={railOpen}
            aria-controls="command-executions-rail"
            onClick={() => setRailOpen((open) => !open)}
            className="ui-button ui-button-secondary ui-button-compact ml-auto shrink-0 lg:hidden"
          >
            {railOpen ? t('executions.rail.hide') : t('executions.rail.show')}
          </button>
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto overscroll-contain p-2.5 lg:grid lg:grid-cols-[minmax(180px,1fr)_minmax(0,2fr)] lg:gap-3 lg:overflow-hidden">
          <div
            id="command-executions-rail"
            className={`${railOpen ? 'flex' : 'hidden'} min-h-0 min-w-0 shrink-0 flex-col gap-2 lg:flex`}
          >
            {page ? (
              <>
                <SummaryRail page={page} />
                <Attention page={page} onSelectProgram={toggleProgram} />
                <Programs
                  page={page}
                  filterText={programText}
                  onFilterText={setProgramText}
                  onSelect={toggleProgram}
                />
              </>
            ) : null}
          </div>
          <div className="flex min-h-[220px] min-w-0 flex-1 flex-col lg:min-h-0">
            <div className="flex flex-wrap items-center gap-1.5">
              <SearchField
                size="sm"
                value={text}
                onChange={setText}
                placeholder={t('executions.search')}
                label={t('executions.searchLabel')}
                className="flex-1"
              />
              <SegmentedControl
                kind="pressed"
                size="sm"
                className="shrink-0"
                label={t('executions.sort')}
                items={COMMAND_SORTS.map((sort) => ({ value: sort, label: t(SORT_LABEL[sort]) }))}
                value={query.sort}
                onChange={(sort) => update({ sort })}
              />
            </div>
            {page && query.program ? (
              <button
                type="button"
                onClick={() => update({ program: null })}
                className="ui-focus-ring mt-1 w-fit rounded px-1 text-left text-[12px] ui-link"
              >
                {t('executions.rail.programTipOn', { name: query.program })}
              </button>
            ) : null}
            <CommandList
              page={page}
              error={error}
              executions={executions}
              more={more}
              moreError={moreError}
              loading={loading}
              jobId={jobId}
              onRetry={() => update({})}
              onShowMore={showMore}
              onOpenPoint={onOpenPoint}
              onOpenTurn={onOpenTurn}
            />
            {page ? <Coverage page={page} shown={executions.length} /> : null}
          </div>
        </div>
      </div>
    </section>
  );
}

function Chip({
  active,
  title,
  onClick,
  children,
}: {
  active: boolean;
  title?: string;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={active}
      title={title}
      onClick={onClick}
      className={`ui-focus-ring min-h-8 rounded-full border px-2.5 text-[12px] tabular-nums ${
        active
          ? 'border-accent bg-accent/10 text-foreground'
          : 'border-border text-muted hover:text-foreground'
      }`}
    >
      {children}
    </button>
  );
}

function CommandList({
  page,
  error,
  executions,
  more,
  moreError,
  loading,
  jobId,
  onRetry,
  onShowMore,
  onOpenPoint,
  onOpenTurn,
}: {
  page: ThreadCommandsApi | null;
  error: Message | null;
  executions: CommandExecutionApi[];
  more: string | null;
  moreError: boolean;
  loading: boolean;
  jobId: string;
  onRetry: () => void;
  onShowMore: () => void;
  onOpenPoint: OpenPoint;
  onOpenTurn: OpenTurn;
}) {
  const { t } = useLocale();
  if (!page && error) {
    const heading = t('executions.loadError');
    // A failure with no words of its own says the heading's sentence: say it once.
    const detail = say(t, error);
    return (
      <RetryNotice
        className="mt-2 rounded-md border border-border px-2 py-1.5 text-[12px]"
        message={heading}
        detail={detail === heading ? undefined : detail}
        onRetry={onRetry}
      />
    );
  }
  if (!page) {
    return (
      <p
        role="status"
        className="mt-2 rounded-md border border-border px-2 py-1.5 text-[12px] text-muted"
      >
        {t('executions.details.loading')}
      </p>
    );
  }
  if (page.executions.length === 0) {
    return (
      <p className="mt-2 rounded-md border border-border px-2 py-1.5 text-[12px] text-secondary">
        {t(page.summary.total === 0 ? 'executions.empty' : 'executions.noMatch')}
      </p>
    );
  }
  return (
    <ul
      aria-label={t('executions.title')}
      className="mt-1.5 min-h-[120px] flex-1 overflow-y-auto overscroll-contain"
    >
      {executions.map((execution) => (
        <CommandRow
          key={execution.id}
          execution={execution}
          jobId={jobId}
          onOpenPoint={onOpenPoint}
          onOpenTurn={onOpenTurn}
        />
      ))}
      {more ? (
        <li className="flex items-center gap-2 px-1 py-1">
          {moreError ? (
            <span className="text-[12px] text-secondary">{t('files.moreError')}</span>
          ) : null}
          <button
            type="button"
            onClick={onShowMore}
            disabled={loading}
            className="ui-button ui-button-secondary ui-button-compact flex-1"
          >
            {t(moreError ? 'common.retry' : 'executions.page.showMore')}
          </button>
        </li>
      ) : null}
    </ul>
  );
}

/** A later page repeating a row already shown is the same execution, once. */
function dedupe(rows: CommandExecutionApi[]): CommandExecutionApi[] {
  const seen = new Set<string>();
  return rows.filter((row) => {
    if (seen.has(row.id)) return false;
    seen.add(row.id);
    return true;
  });
}
