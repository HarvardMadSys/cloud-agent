'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useRef, useState } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { Select } from '@/components/ui/Select';
import {
  getAdminUsage,
  type AdminUsage,
  type AdminUsageDay,
  type AdminUsageFilters,
} from '@/lib/api/adminUsage';
import { getErrorMessage } from '@/lib/utils/errors';

import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from '../AdminPageHeader';
import {
  accessDenied,
  AdminRequired,
  dateTime,
  ErrorNotice,
  ICON_BUTTON,
  number,
  TOOLBAR_SELECT,
} from '../shared';
import {
  formatMetric,
  IDENTITY_LABELS,
  isPartialDay,
  metricValue,
  notFinal,
  previousWindow,
  shortDay,
  tickIndexes,
  type UsageMetric,
} from './dashboard';
import { costHint, HEADLINE, Headline, showsCost } from './Headline';
import {
  activityHref,
  IDENTITY_KEYS,
  PRESETS,
  presetKey,
  runsHref,
  selectionFromQuery,
  urlFor,
  windowFor,
} from './present';
import { ArrowIcon, Ranking, type RankedDimension } from './Ranking';
import { UsageSkeleton } from './UsageSkeleton';

//: What a Usage selection is, said once as the window control's tooltip.
const BASIS =
  'Turns created in this window, with the tokens their agents reported. Days are UTC. A running turn may not be fully counted yet.';

const CHART_METRICS: { metric: UsageMetric; label: string }[] = [
  { metric: 'tokens_in', label: 'Input tokens' },
  { metric: 'tokens_out', label: 'Output tokens' },
  { metric: 'turns', label: 'Turns' },
];

type IdentityKey = (typeof IDENTITY_KEYS)[number];

const RANKINGS = 'grid-cols-[repeat(auto-fit,minmax(min(100%,28rem),1fr))]';
//: The cost column and its gap take another 5.5rem, and an account's link 1.5rem.
const WIDE_RANKINGS = 'grid-cols-[repeat(auto-fit,minmax(min(100%,35rem),1fr))]';

export default function AdminUsagePage() {
  const { state } = useAuth();
  // Subscribed here, one level above the panel, so a URL change re-renders
  // this page rather than only the component that happens to read it.
  const query = useSearchParams().toString();
  // The panel writes its selection into the address bar, and the router hands
  // that write back here as a new query. It is the selection already on
  // screen, so only a query the panel did not write starts a new panel.
  const written = useRef<string | null>(null);
  const seen = useRef(query);
  const [panel, setPanel] = useState({ query, version: 0 });
  useEffect(() => {
    if (query === seen.current) return;
    seen.current = query;
    if (query !== written.current) {
      setPanel((current) => ({ query, version: current.version + 1 }));
    }
  }, [query]);
  const onWrite = useCallback((next: string) => {
    written.current = next;
  }, []);
  if (!hasAgentPermission(state.user?.agent_access, 'agent.admin')) return <AdminRequired />;
  return (
    <Suspense fallback={<UsageSkeleton headline={HEADLINE} />}>
      <UsageView
        key={`${state.user?.id ?? 'admin'}:${panel.version}`}
        initialQuery={panel.query}
        onWrite={onWrite}
      />
    </Suspense>
  );
}

function UsageView({
  initialQuery,
  onWrite,
}: {
  initialQuery: string;
  onWrite: (query: string) => void;
}) {
  const linked = selectionFromQuery(initialQuery);
  // The absolute window this page reads. A link supplies it; otherwise the
  // default is resolved once, so a reload of the same URL selects the same turns.
  const [filters, setFilters] = useState<AdminUsageFilters>(() => linked.filters ?? windowFor(7));
  // The preset the window is. A link's window is one only while it still ends
  // now; a preset chosen here stays chosen as the clock moves on.
  const [windowKey, setWindowKey] = useState(() =>
    linked.filters ? presetKey(linked.filters) : '7',
  );
  // A linked window stays exactly as linked. One chosen here re-anchors at now
  // on Refresh, which is what refreshing "the last 7 days" means.
  const [linkedWindow, setLinkedWindow] = useState(linked.linked);
  // A link this page cannot serve. Choosing a window replaces it.
  const [linkError, setLinkError] = useState<string | null>(linked.error);
  // Each result carries the selection that produced it. A result from another
  // selection is never shown beside links built from the current one.
  const [result, setResult] = useState<{ selection: string; usage: AdminUsage } | null>(null);
  const [previous, setPrevious] = useState<{ selection: string; usage: AdminUsage } | null>(null);
  const [loading, setLoading] = useState(!linked.error);
  const [error, setError] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);

  const selectionKey = JSON.stringify(filters);
  const current = result?.selection === selectionKey ? result.usage : null;
  const before = previous?.selection === selectionKey ? previous.usage : null;

  useEffect(() => {
    // A link this page cannot serve stays in the address bar as it is:
    // replacing it would hide the link being reported.
    if (linkError) return;
    const next = urlFor(window.location.pathname, filters);
    onWrite(next.slice(next.indexOf('?') + 1));
    window.history.replaceState(null, '', next);
  }, [filters, linkError, onWrite]);

  useEffect(() => {
    if (linkError) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    getAdminUsage(filters, controller.signal)
      .then((next) => {
        if (!controller.signal.aborted) setResult({ selection: selectionKey, usage: next });
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        if (accessDenied(e)) {
          // A revoked session must not keep showing the numbers it already has.
          setDenied(true);
          setResult(null);
        } else {
          setError(getErrorMessage(e));
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    // The same selection one window earlier, for the change beside each
    // number. It is only a comparison: when it cannot be read, the numbers
    // are shown without one.
    const earlier = previousWindow(filters);
    if (earlier) {
      getAdminUsage(earlier, controller.signal)
        .then((next) => {
          if (!controller.signal.aborted) setPrevious({ selection: selectionKey, usage: next });
        })
        .catch(() => {});
    }
    return () => controller.abort();
  }, [filters, selectionKey, linkError]);

  function chooseWindow(key: string) {
    const days = PRESETS.find((preset) => preset.key === key)?.days;
    if (!days) return;
    setWindowKey(key);
    setLinkedWindow(false);
    // Choosing a window is the selection a broken link could not provide.
    setLinkError(null);
    setFilters((selected) => ({ ...identities(selected), ...windowFor(days) }));
  }

  function refresh() {
    const days = PRESETS.find((preset) => preset.key === windowKey)?.days;
    setFilters((selected) =>
      linkedWindow || !days ? { ...selected } : { ...selected, ...windowFor(days) },
    );
  }

  // Narrowing keeps the window on screen: only choosing a window moves it.
  const narrow = useCallback((dimension: RankedDimension, key: string) => {
    setFilters((selected) => ({ ...selected, [dimension]: key }));
  }, []);

  function widen(key: IdentityKey) {
    setFilters((selected) => {
      const next = { ...selected };
      delete next[key];
      return next;
    });
  }

  if (denied) return <AdminRequired />;

  const narrowedBy = IDENTITY_KEYS.filter((key) => filters[key]);
  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <AdminPageHeader
          section="Usage"
          description="Review the token usage agents reported across users, sessions, and agent turns. Only calls an agent can tie to a turn are counted (Codex subagent work that outlives its turn is not), so providers may bill more. Each owner’s provider bills its own connection; only the models this deployment provides have an estimated cost here, at their listed prices."
        />
        <AdminNavigation current="usage" />

        <h2 className="sr-only">Usage</h2>
        <div className="ui-card mt-6 flex flex-wrap items-center gap-3 p-3">
          <Select
            aria-label="Turn created"
            title={BASIS}
            className={`${TOOLBAR_SELECT} shrink-0`}
            value={windowKey}
            onValueChange={chooseWindow}
            options={[
              ...PRESETS.map((preset) => ({ value: preset.key, label: preset.label })),
              ...(windowKey === 'custom' ? [{ value: 'custom', label: 'Custom' }] : []),
            ]}
          />
          {windowKey === 'custom' && !linkError && (
            <span className="text-xs text-gray-500 dark:text-gray-400">
              {shortDay(filters.since)} – {shortDay(filters.until)}
            </span>
          )}
          {!linkError &&
            narrowedBy.map((key) => (
              <FilterChip
                key={key}
                label={IDENTITY_LABELS[key]}
                value={filters[key] ?? ''}
                onRemove={() => widen(key)}
              />
            ))}
          <div className="ml-auto flex flex-wrap items-center gap-1">
            {!linkError && (
              <Link
                href={activityHref(filters)}
                prefetch={false}
                className="ui-button ui-button-ghost min-h-11"
              >
                Open in Activity
                <ArrowIcon />
              </Link>
            )}
            <button
              className={ICON_BUTTON}
              type="button"
              aria-label="Refresh"
              title="Refresh"
              disabled={loading || Boolean(linkError)}
              onClick={refresh}
            >
              <svg
                aria-hidden
                viewBox="0 0 20 20"
                fill="none"
                stroke="currentColor"
                strokeWidth={1.6}
                className="h-4 w-4"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  d="M16.3 10a6.3 6.3 0 1 1-1.85-4.45M16.3 3.8v3.4h-3.4"
                />
              </svg>
            </button>
          </div>
        </div>

        {linkError ? (
          <ErrorNotice>{linkError} Choose a window to read a selection instead.</ErrorNotice>
        ) : (
          error && (
            <ErrorNotice>
              {error}
              {current ? (
                ' The numbers below are from the previous read.'
              ) : (
                <button type="button" className="ml-3 underline" onClick={refresh}>
                  Retry
                </button>
              )}
            </ErrorNotice>
          )
        )}

        {loading && !current ? (
          <UsageSkeleton headline={HEADLINE} />
        ) : (
          current && (
            <Dashboard usage={current} previous={before} filters={filters} onNarrow={narrow} />
          )
        )}
      </section>
    </div>
  );
}

function Dashboard({
  usage,
  previous,
  filters,
  onNarrow,
}: {
  usage: AdminUsage;
  previous: AdminUsage | null;
  filters: AdminUsageFilters;
  onNarrow: (dimension: RankedDimension, key: string) => void;
}) {
  const summary = usage.summary;
  if (summary.run_count === 0) {
    return (
      <p className="mt-10 text-sm text-gray-500 dark:text-gray-400">
        No turns were created in this window.
      </p>
    );
  }
  const unfinished = notFinal(summary);
  const cost = usage.provided_cost;
  const priced = showsCost(cost, previous?.provided_cost ?? null);
  return (
    <>
      <Headline
        summary={summary}
        previous={previous?.summary ?? null}
        cost={cost}
        previousCost={previous?.provided_cost ?? null}
        filters={filters}
      />
      {unfinished.clauses.length > 0 && (
        <p
          className="mt-5 text-xs text-gray-500 dark:text-gray-400"
          title={[
            ...unfinished.detail,
            `Usage is read from a cache; the oldest read is from ${dateTime(summary.oldest_queried_at)}.`,
          ].join('\n')}
        >
          Not final: {unfinished.clauses.join(' · ')}.
        </p>
      )}
      <DailyChart days={usage.days} filters={filters} />
      {/* Side by side only where each list is wide enough for the names it ranks,
          beside the cost column too where there is one. */}
      <div className={`mt-12 grid ${priced ? WIDE_RANKINGS : RANKINGS} gap-x-12 gap-y-10`}>
        <Ranking
          title="Users"
          noun="user"
          dimension="user_id"
          breakdown={usage.by_user}
          whole={summary}
          filters={filters}
          accounts={usage.accounts}
          costs={priced ? cost.by_user : null}
          costHint={priced ? costHint(cost) : ''}
          onNarrow={onNarrow}
        />
        <Ranking
          title="Models"
          noun="model"
          dimension="model"
          breakdown={usage.by_model}
          whole={summary}
          filters={filters}
          costs={priced ? cost.by_model : null}
          costHint={priced ? costHint(cost) : ''}
          onNarrow={onNarrow}
        />
      </div>
    </>
  );
}

function DailyChart({ days, filters }: { days: AdminUsageDay[]; filters: AdminUsageFilters }) {
  const [metric, setMetric] = useState<UsageMetric>('tokens_in');
  const [pointed, setPointed] = useState<number | null>(null);
  if (days.length === 0) return null;
  const values = days.map((day) => metricValue(day.usage, metric));
  const peak = Math.max(0, ...values.map((value) => value ?? 0));
  const ticks = new Set(tickIndexes(days.length));
  // The day being read out: the one pointed at, otherwise the latest.
  const shown = pointed !== null && pointed < days.length ? pointed : days.length - 1;
  const label = CHART_METRICS.find((item) => item.metric === metric)?.label ?? '';
  return (
    <section aria-label={`${label} by day`} className="mt-10">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div
          role="group"
          aria-label="Chart"
          className="inline-flex rounded-lg bg-gray-100 p-0.5 dark:bg-white/5"
        >
          {CHART_METRICS.map((item) => (
            <button
              key={item.metric}
              type="button"
              aria-pressed={item.metric === metric}
              onClick={() => setMetric(item.metric)}
              className={`rounded-md px-3 py-1 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-crimson ${
                item.metric === metric
                  ? 'bg-white text-gray-900 shadow-sm dark:bg-gray-800 dark:text-gray-50'
                  : 'text-gray-500 hover:text-gray-900 dark:text-gray-400 dark:hover:text-gray-100'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
        <p className="text-xs tabular-nums text-gray-500 dark:text-gray-400">
          {dayReading(days[shown], metric)}
        </p>
      </div>
      <div className="relative mt-4 h-44 border-b border-gray-200 dark:border-white/10">
        <div className="absolute inset-x-0 top-0 border-t border-dashed border-gray-200 dark:border-white/10" />
        <span className="absolute left-0 top-1 text-[12px] tabular-nums text-muted">
          {formatMetric(peak)}
        </span>
        <div className="flex h-full items-end gap-[3px] pt-6">
          {days.map((day, index) => {
            const value = values[index];
            const height = peak > 0 && value ? Math.max(2, (value / peak) * 100) : 0;
            // A day with turns but no recorded value is unknown, not zero, so
            // it is marked instead of drawn as an empty bar.
            const unknown = value === null && day.usage.run_count > 0;
            const href = runsHref(filters, {
              dimension: 'day',
              since: day.since,
              until: day.until,
            });
            return (
              <Link
                key={day.date}
                href={href ?? activityHref(filters)}
                prefetch={false}
                aria-label={dayReading(day, metric)}
                onMouseEnter={() => setPointed(index)}
                onMouseLeave={() => setPointed(null)}
                onFocus={() => setPointed(index)}
                onBlur={() => setPointed(null)}
                className="group flex h-full min-w-0 flex-1 items-end justify-center focus-visible:outline-none"
              >
                {unknown ? (
                  <span className="block w-full max-w-10 border-t-2 border-dotted border-gray-400 dark:border-gray-500" />
                ) : (
                  <span
                    className={`block w-full max-w-10 rounded-t-sm transition-colors group-focus-visible:ring-2 group-focus-visible:ring-crimson ${
                      index === pointed
                        ? 'bg-gray-500 dark:bg-white/50'
                        : 'bg-gray-300 group-hover:bg-gray-500 dark:bg-white/20 dark:group-hover:bg-white/50'
                    } ${isPartialDay(day) ? 'opacity-60' : ''}`}
                    style={{ height: `${height}%` }}
                  />
                )}
              </Link>
            );
          })}
        </div>
      </div>
      <div className="relative mt-1.5 h-4 text-[12px] tabular-nums text-muted">
        {days.map((day, index) =>
          ticks.has(index) ? (
            <span
              key={day.date}
              className="absolute top-0 whitespace-nowrap"
              style={tickPosition(index, days.length)}
            >
              {shortDay(day.date)}
            </span>
          ) : null,
        )}
      </div>
    </section>
  );
}

/** Where a day's label sits: under its bar, kept inside the chart at both ends. */
function tickPosition(index: number, total: number): React.CSSProperties {
  if (index === 0) return { left: 0 };
  if (index === total - 1) return { right: 0 };
  return { left: `${((index + 0.5) / total) * 100}%`, transform: 'translateX(-50%)' };
}

/** One day as the chart reads it out: `Sep 23 · 1.2M · 17 turns`. */
function dayReading(day: AdminUsageDay, metric: UsageMetric): string {
  const name = `${shortDay(day.date)}${isPartialDay(day) ? ' (part of the day)' : ''}`;
  const turns = day.usage.run_count;
  if (turns === 0) return `${name} · no turns`;
  const value = metricValue(day.usage, metric);
  const turnText = `${number(turns)} turn${turns === 1 ? '' : 's'}`;
  if (metric === 'turns') return `${name} · ${turnText}`;
  if (value === null) return `${name} · ${turnText}, no usage reported yet`;
  return `${name} · ${formatMetric(value)} · ${turnText}`;
}

function FilterChip({
  label,
  value,
  onRemove,
}: {
  label: string;
  value: string;
  onRemove: () => void;
}) {
  return (
    <span className="inline-flex min-h-9 min-w-0 max-w-xs items-center gap-1.5 rounded-lg bg-surface-muted pl-3 pr-1 text-xs text-foreground">
      <span className="text-gray-500 dark:text-gray-400">{label}</span>
      <span className="min-w-0 truncate font-mono" title={value}>
        {value}
      </span>
      <button
        type="button"
        onClick={onRemove}
        aria-label={`Remove the ${label.toLowerCase()} filter`}
        className="ui-icon-button ui-button-ghost h-8 w-8 shrink-0"
      >
        <svg aria-hidden viewBox="0 0 16 16" fill="none" stroke="currentColor" className="h-3 w-3">
          <path strokeWidth={1.6} strokeLinecap="round" d="M4.5 4.5l7 7m0-7l-7 7" />
        </svg>
      </button>
    </span>
  );
}

/** The identities of a selection, without its window. */
function identities(filters: AdminUsageFilters): AdminUsageFilters {
  const kept: AdminUsageFilters = {};
  for (const key of IDENTITY_KEYS) {
    if (filters[key]) kept[key] = filters[key];
  }
  return kept;
}
