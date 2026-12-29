'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';

import { ListStale } from '@/components/features/admin/list/ListHead';
import { AppliedFilters } from '@/components/features/admin/list/FilterPanel';
import { linkFilter } from '@/components/features/admin/list/listFilters';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { buttonClass } from '@/components/ui/Button';
import { Outlined } from '@/components/ui/Outlined';
import { PageHeader } from '@/components/ui/PageHeader';
import { RefreshButton } from '@/components/ui/RefreshButton';
import { RetryNotice } from '@/components/ui/RetryNotice';
import type { AdminUsageFilters } from '@/lib/api/adminUsage';

import { useAccountNames } from '../accountNames';
import { useAdminView, type AdminView } from '../adminKept';
import { AdminPage } from '../AdminPage';
import { FILTER_ROW, Notice } from '../console';
import { selectionKey } from '../reads/selectionKey';
import { usage } from '../reads/usage';
import { AdminRequired } from '../shared';
import { useAdminRead } from '../useAdminRead';
import { useQueryFilters } from '../useQueryFilters';
import { WindowFigures, NoTurns } from './WindowFigures';
import { IDENTITY_LABELS, previousWindow } from './dashboard';
import { DATES, PERIOD, PeriodDays, PeriodSelect } from './Period';
import {
  activityHref,
  daysOf,
  daysWindow,
  IDENTITY_KEYS,
  openDays,
  PERIODS,
  presetKey,
  selectionFromQuery,
  usageQuery,
  windowFor,
} from './present';
import type { RankedDimension } from './Ranking';
import { UsageOutline } from './UsageOutline';

const USAGE_ABOUT = (
  <>
    <p>
      Turns created in the window you choose, with the tokens their agents reported. Days are UTC.
    </p>
    <p>
      Only calls an agent can tie to a turn are counted, so providers may bill more. Each owner’s
      provider bills its own connection; only the models this deployment provides have a cost here,
      estimated at their listed prices.
    </p>
  </>
);

type IdentityKey = (typeof IDENTITY_KEYS)[number];

interface UsageSelection {
  /** Of a window that ends now, its length or its first day; null for one with its own ends. */
  days: number | string | null;
  filters: AdminUsageFilters;
  refreshKey: number;
  enabled: boolean;
}

type UsageRead = Awaited<ReturnType<typeof usage.read>>;

/** A kept answer about the window before can be of an earlier hour, and so of a shorter one. */
function precedes(before: UsageRead, after: UsageRead): boolean {
  const wanted = previousWindow(after.filters);
  return (
    wanted !== null &&
    Date.parse(before.filters.since ?? '') === Date.parse(wanted.since ?? '') &&
    Date.parse(before.filters.until ?? '') === Date.parse(wanted.until ?? '')
  );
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
  const next = { view, data, before: data && before && precedes(before, data) ? before : null };
  const [last, setLast] = useState(next);
  const waiting = reading && data !== null && last.view === view && last.before !== null;
  if (!waiting && (last.view !== view || last.data !== next.data || last.before !== next.before)) {
    setLast(next);
  }
  return { shown: waiting ? last : next, waiting };
}

/** Why the last read of a selection failed, also while it is read again. */
function useFailure(selection: string, error: string | null, reading: boolean): string | null {
  const [last, setLast] = useState({ selection, error });
  const own = last.selection === selection;
  if (!reading && !(own && last.error === error)) setLast({ selection, error });
  return reading && own ? last.error : error;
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
    current: shown.data,
    previous: shown.before?.usage ?? null,
    // Kept numbers are of the window they were read for, and so are the links beside them.
    shownFilters: shown.data?.filters ?? filters,
    failure: useFailure(JSON.stringify(selectionKey(days, filters)), error, loading),
    loading: loading || waiting,
  };
}

interface UsageView {
  /** Absolute, resolved once, so a reload of the same address selects the same turns. */
  filters: AdminUsageFilters;
  windowKey: string;
  /** Its days are on screen, to choose others. */
  dates: boolean;
  /** A linked window stays exactly as linked. One chosen here re-anchors at now on Refresh. */
  linked: boolean;
  /** Why the link in the address bar cannot be read. */
  error: string | null;
}

function viewFromQuery(query: string): UsageView {
  const { filters, linked, error } = selectionFromQuery(query);
  if (!filters) return { filters: windowFor(7), windowKey: '7', dates: false, linked, error };
  const windowKey = presetKey(filters, new Date(), PERIODS);
  return { filters, windowKey, dates: windowKey === 'custom', linked, error };
}

const queryFromView = ({ filters, error }: UsageView) => (error ? null : usageQuery(filters));

const lengthOf = (windowKey: string) => PERIODS.find(({ key }) => key === windowKey)?.days ?? null;

/** Another window for the same identities. */
function withWindow(view: UsageView, window: AdminUsageFilters, windowKey: string): UsageView {
  const kept = Object.fromEntries(
    IDENTITY_KEYS.filter((key) => view.filters[key]).map((key) => [key, view.filters[key]]),
  );
  return {
    filters: { ...kept, ...window },
    windowKey,
    dates: windowKey === 'custom',
    linked: false,
    error: null,
  };
}

function withPeriod(view: UsageView, period: string): UsageView {
  // Its days are shown first, and the window stays until another day is chosen.
  if (period === DATES)
    return { ...view, dates: true, linked: view.linked && !view.error, error: null };
  const length = lengthOf(period);
  return length === null ? view : withWindow(view, windowFor(length), period);
}

/** The same window as of now, unless a link gave its ends. */
function asOfNow(view: UsageView): UsageView {
  if (view.linked) return view;
  const length = lengthOf(view.windowKey);
  const window = length === null ? daysWindow(...daysOf(view.filters)) : windowFor(length);
  return { ...view, filters: { ...view.filters, ...window } };
}

/** What tells the window from others however late it ends: its length or its first day. */
const movingWindow = ({ linked, windowKey, filters }: UsageView) =>
  linked ? null : (lengthOf(windowKey) ?? openDays(filters));

export default function AdminUsagePage() {
  const [view, setView] = useQueryFilters(viewFromQuery, queryFromView);
  const { filters, error: linkError } = view;
  const [refreshKey, setRefreshKey] = useState(0);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  const read = useUsage(
    { days: movingWindow(view), filters, refreshKey, enabled: !linkError },
    onDenied,
  );

  const change = useCallback(
    (next: Partial<AdminUsageFilters>) =>
      setView((last) => ({ ...last, filters: { ...last.filters, ...next } })),
    [setView],
  );
  const narrow = useCallback(
    (dimension: RankedDimension, key: string) => change({ [dimension]: key }),
    [change],
  );
  const narrowedBy = linkError ? [] : IDENTITY_KEYS.filter((key) => filters[key]);
  const clearFilters = () =>
    change(Object.fromEntries(IDENTITY_KEYS.map((key) => [key, undefined])));

  function refresh() {
    setView(asOfNow);
    setRefreshKey((value) => value + 1);
  }

  if (denied) return <AdminRequired />;

  return (
    <AdminPage section="usage">
      <PageHeader
        title="Usage"
        about={USAGE_ABOUT}
        actions={
          <>
            {!linkError && (
              <Link
                href={activityHref(read.shownFilters)}
                prefetch={false}
                aria-label="Open in Activity"
                title="Open in Activity"
                className={`${buttonClass('ghost')} max-sm:-ml-3`}
              >
                Activity
              </Link>
            )}
            <PeriodSelect
              value={view.dates ? DATES : view.windowKey}
              onChange={(period) => setView((last) => withPeriod(last, period))}
            />
            <RefreshButton busy={read.loading || Boolean(linkError)} onClick={refresh} />
          </>
        }
      />

      {/* It stays, so that the focus goes on once the last button in it has gone. */}
      <div className={view.dates || narrowedBy.length > 0 ? FILTER_ROW : 'hidden'}>
        {view.dates && (
          <PeriodDays
            filters={filters}
            onChange={(from, to) =>
              setView((last) => withWindow(last, daysWindow(from, to), 'custom'))
            }
          />
        )}
        <Identities filters={filters} keys={narrowedBy} onChange={change} onClear={clearFilters} />
      </div>

      {linkError ? (
        <Notice error>{linkError} Choose a window to read a selection instead.</Notice>
      ) : (
        <Figures
          {...read}
          onRefresh={refresh}
          onNarrow={narrow}
          onClearFilters={narrowedBy.length > 0 ? clearFilters : undefined}
        />
      )}
    </AdminPage>
  );
}

/** The figures of the selection, or what stands in their place. */
function Figures({
  current,
  previous,
  shownFilters,
  failure,
  loading,
  onRefresh,
  onNarrow,
  onClearFilters,
}: ReturnType<typeof useUsage> & {
  onRefresh: () => void;
  onNarrow: (dimension: RankedDimension, key: string) => void;
  /** Where something besides the window holds them. */
  onClearFilters?: () => void;
}) {
  let body = (
    <RetryNotice
      layout="center"
      message="Could not load usage."
      detail={failure}
      label="Try again"
      onRetry={onRefresh}
      className="py-10 text-sm"
    />
  );
  if (current?.usage.summary.run_count === 0) body = <NoTurns onClearFilters={onClearFilters} />;
  else if (current)
    body = (
      <WindowFigures
        usage={current.usage}
        readAt={current.read_at}
        previous={previous}
        filters={shownFilters}
        onNarrow={onNarrow}
      />
    );
  return (
    <>
      {current && failure !== null && (
        <ListStale readAt={current.read_at} reason={failure} busy={loading} onRetry={onRefresh} />
      )}
      <Outlined
        name="admin:usage"
        loading={loading && !current}
        label="Loading usage…"
        outline={<UsageOutline filters={shownFilters} />}
      >
        {body}
      </Outlined>
    </>
  );
}

/** Whom and what the figures are held to, each with the button that ends it. */
function Identities({
  filters,
  keys,
  onChange,
  onClear,
}: {
  filters: AdminUsageFilters;
  keys: IdentityKey[];
  onChange: (change: Partial<AdminUsageFilters>) => void;
  onClear: () => void;
}) {
  const nameOf = useAccountNames([filters.user_id]);
  return (
    <AppliedFilters
      filters={keys.map((key) => {
        const value = filters[key] ?? '';
        const name = key === 'user_id' ? nameOf(value) : null;
        return linkFilter({
          key,
          label: IDENTITY_LABELS[key],
          applied: (
            <span title={value} className={name ? undefined : 'font-mono'}>
              {name ?? value}
            </span>
          ),
          onRemove: () => onChange({ [key]: undefined }),
        });
      })}
      onClear={onClear}
      onEmptied={() => document.querySelector<HTMLElement>(`[aria-label="${PERIOD}"]`)?.focus()}
    />
  );
}
