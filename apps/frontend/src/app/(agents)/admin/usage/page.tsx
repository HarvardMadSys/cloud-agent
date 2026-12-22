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
  type AdminUsageAggregate,
  type AdminUsageFilters,
} from '@/lib/api/adminUsage';
import { getErrorMessage } from '@/lib/utils/errors';

import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from '../AdminPageHeader';
import { FILTER_ROW, FINE_PRINT, HEAD_ACTIONS, PAGE_HEAD, PAGE_STACK } from '../console';
import {
  accessDenied,
  AdminRequired,
  dateTime,
  ErrorNotice,
  ICON_BUTTON,
  TOOLBAR_SELECT,
} from '../shared';
import { DailyChart } from './DailyChart';
import { IDENTITY_LABELS, notFinal, previousWindow, shortDay } from './dashboard';
import { costHint, HEADLINE, Headline, showsCost } from './Headline';
import {
  activityHref,
  IDENTITY_KEYS,
  PRESETS,
  presetKey,
  selectionFromQuery,
  urlFor,
  windowFor,
} from './present';
import { ArrowIcon, Ranking, type RankedDimension } from './Ranking';
import { rankedCosts } from './rows';
import { UsageSkeleton } from './UsageSkeleton';

//: What a Usage selection is, said once as the window control's tooltip.
const BASIS =
  'Turns created in this window, with the tokens their agents reported. Days are UTC. A running turn may not be fully counted yet.';

type IdentityKey = (typeof IDENTITY_KEYS)[number];

const RANKINGS = 'grid-cols-[repeat(auto-fit,minmax(min(100%,26rem),1fr))]';
//: The cost column takes another 4rem.
const WIDE_RANKINGS = 'grid-cols-[repeat(auto-fit,minmax(min(100%,30rem),1fr))]';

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

  const shown = linkError ? null : current;
  return (
    <div lang="en" className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <div className={PAGE_HEAD}>
          <div className="min-w-0 flex-1 basis-80">
            <AdminPageHeader
              section="Usage"
              description="Review the token usage agents reported across users, sessions, and agent turns."
              details="Only calls an agent can tie to a turn are counted (Codex subagent work that outlives its turn is not), so providers may bill more. Each owner’s provider bills its own connection; only the models this deployment provides have an estimated cost here, at their listed prices."
            />
          </div>
          <HeadActions
            filters={filters}
            windowKey={windowKey}
            broken={Boolean(linkError)}
            loading={loading}
            onWindow={chooseWindow}
            onRefresh={refresh}
          />
        </div>
        <AdminNavigation current="usage" />

        <h2 className="sr-only">Usage</h2>
        <div className={`${PAGE_STACK} mt-4`}>
          <Filters
            filters={linkError ? {} : filters}
            summary={shown?.summary ?? null}
            onRemove={widen}
          />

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
        </div>
      </section>
    </div>
  );
}

/** The actions beside the heading: the selection in Activity, the window, and Refresh. */
function HeadActions({
  filters,
  windowKey,
  broken,
  loading,
  onWindow,
  onRefresh,
}: {
  filters: AdminUsageFilters;
  windowKey: string;
  /** The link this page was opened with cannot be served. */
  broken: boolean;
  loading: boolean;
  onWindow: (key: string) => void;
  onRefresh: () => void;
}) {
  return (
    <div className={HEAD_ACTIONS}>
      {!broken && (
        <Link
          href={activityHref(filters)}
          prefetch={false}
          className="ui-button ui-button-ghost min-h-11"
        >
          Open in Activity
          <ArrowIcon />
        </Link>
      )}
      {windowKey === 'custom' && !broken && (
        <span className="text-xs text-muted">
          {shortDay(filters.since)} – {shortDay(filters.until)}
        </span>
      )}
      <Select
        aria-label="Turn created"
        title={BASIS}
        className={`${TOOLBAR_SELECT} shrink-0`}
        value={windowKey}
        onValueChange={onWindow}
        options={[
          ...PRESETS.map((preset) => ({ value: preset.key, label: preset.label })),
          ...(windowKey === 'custom' ? [{ value: 'custom', label: 'Custom' }] : []),
        ]}
      />
      <button
        className={ICON_BUTTON}
        type="button"
        aria-label="Refresh"
        title="Refresh"
        disabled={loading || broken}
        onClick={onRefresh}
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
  );
}

/**
 * The page's one row of filters: each identity the selection is narrowed to,
 * with a button that removes it, and at the far end what is not final yet.
 * A name in a ranking adds a filter. The row is left out while it has neither.
 */
function Filters({
  filters,
  summary,
  onRemove,
}: {
  filters: AdminUsageFilters;
  summary: AdminUsageAggregate | null;
  onRemove: (key: IdentityKey) => void;
}) {
  const narrowedBy = IDENTITY_KEYS.filter((key) => filters[key]);
  const unfinished = summary && summary.run_count > 0 ? notFinal(summary) : null;
  const pending = unfinished !== null && unfinished.clauses.length > 0;
  if (narrowedBy.length === 0 && !pending) return null;
  return (
    <div className={FILTER_ROW}>
      {narrowedBy.map((key) => (
        <FilterChip
          key={key}
          label={IDENTITY_LABELS[key]}
          value={filters[key] ?? ''}
          onRemove={() => onRemove(key)}
        />
      ))}
      {summary && unfinished && pending && (
        <p
          className={`${FINE_PRINT} ml-auto`}
          title={[
            ...unfinished.detail,
            `Usage is read from a cache; the oldest read is from ${dateTime(summary.oldest_queried_at)}.`,
          ].join('\n')}
        >
          Not final: {unfinished.clauses.join(' · ')}.
        </p>
      )}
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
    return <p className="text-sm text-secondary">No turns were created in this window.</p>;
  }
  const cost = usage.provided_cost;
  const priced = showsCost(cost);
  return (
    <>
      <Headline
        summary={summary}
        previous={previous?.summary ?? null}
        cost={cost}
        filters={filters}
      />
      <DailyChart days={usage.days} filters={filters} />
      {/* Side by side only where each table is wide enough for the names it ranks,
          beside the cost column too where there is one. */}
      <div className={`mt-2 grid ${priced ? WIDE_RANKINGS : RANKINGS} gap-x-8 gap-y-8`}>
        <Ranking
          title="Users"
          noun="user"
          dimension="user_id"
          breakdown={usage.by_user}
          whole={summary}
          filters={filters}
          accounts={usage.accounts}
          costs={priced ? rankedCosts(cost, 'user') : null}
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
          costs={priced ? rankedCosts(cost, 'model') : null}
          costHint={priced ? costHint(cost) : ''}
          onNarrow={onNarrow}
        />
      </div>
    </>
  );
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
    <span className="inline-flex min-h-9 min-w-0 max-w-xs items-center gap-1.5 rounded-lg border border-border pl-3 pr-1 text-xs text-foreground">
      <span className="text-secondary">{label}</span>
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
