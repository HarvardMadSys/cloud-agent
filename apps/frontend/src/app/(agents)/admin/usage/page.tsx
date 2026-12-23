'use client';

import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';

import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { Select } from '@/components/ui/Select';
import { CloseIcon } from '@/components/ui/icons';
import type { AdminUsage, AdminUsageAggregate, AdminUsageFilters } from '@/lib/api/adminUsage';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { EmptyState } from '@/components/ui/EmptyState';
import { useAdminView, type AdminView } from '../adminKept';
import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE } from '../adminPage';
import { usage } from '../reads/usage';
import { FILTER_ROW, FINE_PRINT, Notice, PAGE_STACK } from '../console';
import { useAdminRead } from '../measurements/useAdminRead';
import { AdminRequired, ICON_BUTTON, TOOLBAR_SELECT } from '../shared';
import { PageHeader } from '@/components/ui/PageHeader';
import { DailyChart } from './DailyChart';
import { IDENTITY_LABELS, notFinal, previousWindow, shortDay } from './dashboard';
import { costHint, Headline, showsCost } from './Headline';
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

const BASIS =
  'Turns created in this window, with the tokens their agents reported. Days are UTC. A running turn may not be fully counted yet.';

type IdentityKey = (typeof IDENTITY_KEYS)[number];

const RANKINGS = 'grid-cols-[repeat(auto-fit,minmax(min(100%,26rem),1fr))]';
// The cost column takes another 4rem.
const WIDE_RANKINGS = 'grid-cols-[repeat(auto-fit,minmax(min(100%,30rem),1fr))]';

export default function AdminUsagePage() {
  const query = useSearchParams().toString();
  // The router hands the panel's own address-bar write back here as a new query; only a query the
  // panel did not write starts a new panel.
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
  return <UsageView key={panel.version} initialQuery={panel.query} onWrite={onWrite} />;
}

interface UsageSelection {
  /** The length of a window that ends now; null for one with its own ends. */
  days: number | null;
  filters: AdminUsageFilters;
  refreshKey: number;
  enabled: boolean;
}

type UsageRead = Awaited<ReturnType<typeof usage.read>>;

function adjoin(before: UsageRead, after: UsageRead): boolean {
  return Date.parse(before.filters.until ?? '') === Date.parse(after.filters.since ?? '');
}

/**
 * A window's numbers with those of the window right before it: a change is only between these two.
 * Where one is shown, both are replaced together, once both are read.
 */
function useWindowPair(
  view: AdminView<UsageRead>,
  data: UsageRead | null,
  before: UsageRead | null,
  reading: boolean,
) {
  const next = { view, data, before: data && before && adjoin(before, data) ? before : null };
  const [last, setLast] = useState(next);
  const waiting = reading && data !== null && last.view === view && last.before !== null;
  if (!waiting && (last.view !== view || last.data !== next.data || last.before !== next.before)) {
    setLast(next);
  }
  return { shown: waiting ? last : next, waiting };
}

function useUsage({ days, filters, refreshKey, enabled }: UsageSelection, onDenied: () => void) {
  const view = useAdminView(usage, days, filters, 'shown');
  const { data, error, loading } = useAdminRead(view, refreshKey, onDenied, enabled);
  // The window before, for the change beside each number. Without it the numbers are shown without
  // one.
  const earlier = previousWindow(filters);
  const { data: before, loading: beforeLoading } = useAdminRead(
    useAdminView(usage, days, earlier ?? filters, 'before'),
    refreshKey,
    onDenied,
    enabled && earlier !== null,
  );
  // The address bar names the window by its ends, and Back opens the page as a link to it.
  const account = useSignedInAccount();
  useEffect(() => {
    if (days !== null && data && !loading) usage.keep(account, data, null, filters, 'shown');
  }, [account, data, days, filters, loading]);
  const { shown, waiting } = useWindowPair(view, data, before, loading || beforeLoading);
  return {
    current: shown.data?.usage ?? null,
    previous: shown.before?.usage ?? null,
    // Kept numbers are of the window they were read for, and so are the links beside them.
    shownFilters: shown.data?.filters ?? filters,
    error,
    loading: loading || waiting,
  };
}

function UsageView({
  initialQuery,
  onWrite,
}: {
  initialQuery: string;
  onWrite: (query: string) => void;
}) {
  const linked = selectionFromQuery(initialQuery);
  // Absolute, resolved once, so a reload of the same URL selects the same turns.
  const [filters, setFilters] = useState<AdminUsageFilters>(() => linked.filters ?? windowFor(7));
  const [windowKey, setWindowKey] = useState(() =>
    linked.filters ? presetKey(linked.filters) : '7',
  );
  // A linked window stays exactly as linked. One chosen here re-anchors at now on Refresh.
  const [linkedWindow, setLinkedWindow] = useState(linked.linked);
  const [linkError, setLinkError] = useState<string | null>(linked.error);
  const [refreshKey, setRefreshKey] = useState(0);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);

  const days = linkedWindow ? null : (PRESETS.find(({ key }) => key === windowKey)?.days ?? null);
  const { current, previous, shownFilters, error, loading } = useUsage(
    { days, filters, refreshKey, enabled: !linkError },
    onDenied,
  );

  useEffect(() => {
    // A link this page cannot serve stays in the address bar: replacing it would hide the link
    // being reported.
    if (linkError) return;
    const next = urlFor(window.location.pathname, filters);
    onWrite(next.slice(next.indexOf('?') + 1));
    window.history.replaceState(null, '', next);
  }, [filters, linkError, onWrite]);

  function chooseWindow(key: string) {
    const length = PRESETS.find((preset) => preset.key === key)?.days;
    if (!length) return;
    setWindowKey(key);
    setLinkedWindow(false);
    setLinkError(null);
    setFilters((selected) => ({ ...identities(selected), ...windowFor(length) }));
  }

  function refresh() {
    if (days !== null) setFilters((selected) => ({ ...selected, ...windowFor(days) }));
    setRefreshKey((value) => value + 1);
  }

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
        <PageHeader
          oneLine
          title="Usage"
          description="Review the token usage agents reported across users, sessions, and agent turns."
          details="Only calls an agent can tie to a turn are counted (Codex subagent work that outlives its turn is not), so providers may bill more. Each owner’s provider bills its own connection; only the models this deployment provides have an estimated cost here, at their listed prices."
          actions={
            <HeadActions
              filters={shownFilters}
              windowKey={windowKey}
              broken={Boolean(linkError)}
              loading={loading}
              onWindow={chooseWindow}
              onRefresh={refresh}
            />
          }
        />
        <AdminNavigation current="usage" />

        <h2 className="sr-only">Usage</h2>
        <div className={`${PAGE_STACK} mt-4`}>
          <Filters
            filters={linkError ? {} : filters}
            summary={shown?.summary ?? null}
            onRemove={widen}
          />

          {linkError ? (
            <Notice error>{linkError} Choose a window to read a selection instead.</Notice>
          ) : (
            error && (
              <RetryNotice
                className="text-sm"
                message={current ? `${error} The numbers below are from the previous read.` : error}
                label="Retry"
                onRetry={current ? undefined : refresh}
              />
            )
          )}

          {loading && !current ? (
            <UsageSkeleton />
          ) : (
            current && (
              <Dashboard
                usage={current}
                previous={previous}
                filters={shownFilters}
                onNarrow={narrow}
              />
            )
          )}
        </div>
      </section>
    </div>
  );
}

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
  broken: boolean;
  loading: boolean;
  onWindow: (key: string) => void;
  onRefresh: () => void;
}) {
  return (
    <>
      {!broken && (
        <Link href={activityHref(filters)} prefetch={false} className="ui-button ui-button-ghost">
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
    </>
  );
}

/** Left out while the selection has no identity filter and nothing is pending. */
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
        <p className={`${FINE_PRINT} ml-auto`} title={unfinished.detail.join('\n')}>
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
    return <EmptyState>No turns were created in this window.</EmptyState>;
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
        <CloseIcon size={12} />
      </button>
    </span>
  );
}

function identities(filters: AdminUsageFilters): AdminUsageFilters {
  const kept: AdminUsageFilters = {};
  for (const key of IDENTITY_KEYS) {
    if (filters[key]) kept[key] = filters[key];
  }
  return kept;
}
