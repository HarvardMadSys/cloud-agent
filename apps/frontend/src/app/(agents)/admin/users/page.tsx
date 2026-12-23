'use client';
// Admin → Users → People: every account in one table, with its access, its
// state and the teams it is in, drawn on the page itself. The counts beside
// the search are its quick views, and the filters stay in the address bar.
import { Suspense, useCallback, useEffect, useState, type ReactNode } from 'react';
import { useAuth } from '@/components/providers/AuthProvider';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import type { ErasureResult } from '@/lib/api/accountAdmin';
import { EmptyState } from '@/components/ui/EmptyState';
import { PageHeader } from '@/components/ui/PageHeader';
import { useAdminView } from '../adminKept';
import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE } from '../adminPage';
import { people, type PeoplePage } from '../reads/users';
import { Notice, PAGE_STACK } from '../console';
import { ErasureSummary, SUMMARY } from './AccountActions';
import { AccountPanel } from './AccountPanel';
import { AccountTools } from './AccountTools';
import { useDensity } from './density';
import { accountLabel } from './naming';
import { queryFromFilters, useUserFilters } from './filters';
import { SMALL_BUTTON, Toolbar } from './Toolbar';
import { useAdminRead } from '../measurements/useAdminRead';
import { Outlined } from '../outlines';
import { AdminRequired } from '../shared';
import { UserTable, UserTableOutline } from './UserTable';
import { UsersTabs } from './UsersTabs';

const PAGE_SIZE = 50;
/** Rows outlined while a view is read for the first time, and how many it has is unknown. */
const OUTLINE_ROWS = 5;
const NO_ACCOUNTS: AccountEntry[] = [];

/** Whose rows are shown, and how often they have been asked for again. */
interface Asked {
  nonce: number;
  /** The rows on screen when an account was changed here: they are not shown any more. */
  outdated: PeoplePage | null;
}

function useAccountRows(view: string, offset: number, onDenied: () => void) {
  const [asked, setAsked] = useState<Asked>({ nonce: 0, outdated: null });
  const { data, error, loading } = useAdminRead(
    useAdminView(people, view, offset),
    asked.nonce,
    onDenied,
  );
  // The counts stay while another view is read, and say how long another page of this one is.
  const [answer, setAnswer] = useState<{ page: PeoplePage; view: string } | null>(null);
  if (data && data !== answer?.page) setAnswer({ page: data, view });
  const page = data === asked.outdated ? null : data;
  const expected =
    answer?.view === view
      ? Math.max(1, Math.min(PAGE_SIZE, answer.page.total - offset))
      : OUTLINE_ROWS;
  return {
    accounts: page?.accounts ?? NO_ACCOUNTS,
    total: answer?.page.total,
    counts: answer?.page.counts,
    error,
    /** Also while rows from before are shown. */
    reading: loading,
    loading: loading && page === null,
    expected,
    refresh: () => setAsked(({ nonce }) => ({ nonce: nonce + 1, outdated: null })),
    changed: () => setAsked(({ nonce }) => ({ nonce: nonce + 1, outdated: data })),
  };
}

/** The team a team filter names, by the name its listed members carry. */
function teamName(accounts: AccountEntry[], teamId: string): string {
  for (const account of accounts) {
    const team = account.teams?.find((candidate) => candidate.id === teamId);
    if (team) return team.name;
  }
  return teamId;
}

/** Previous and Next, once the view runs past one page. */
function Pages({
  offset,
  total,
  loading,
  onMove,
}: {
  offset: number;
  total: number;
  loading: boolean;
  onMove: (offset: number) => void;
}) {
  const t = useT();
  if (offset === 0 && total <= PAGE_SIZE) return null;
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
      <span className="text-xs tabular-nums text-muted">
        {t('adminAccounts.page', {
          from: Math.min(offset + 1, total),
          to: Math.min(offset + PAGE_SIZE, total),
          total,
        })}
      </span>
      <div className="flex gap-2">
        <button
          type="button"
          className={SMALL_BUTTON}
          disabled={loading || offset === 0}
          onClick={() => onMove(Math.max(0, offset - PAGE_SIZE))}
        >
          {t('adminAccounts.previous')}
        </button>
        <button
          type="button"
          className={SMALL_BUTTON}
          disabled={loading || offset + PAGE_SIZE >= total}
          onClick={() => onMove(offset + PAGE_SIZE)}
        >
          {t('adminAccounts.next')}
        </button>
      </div>
    </div>
  );
}

/** What the list holds now: the rows, or why there are none. */
function Rows({
  accounts,
  error,
  table,
}: {
  accounts: AccountEntry[];
  error: string | null;
  table: ReactNode;
}) {
  const t = useT();
  if (error)
    return (
      <>
        <div className="py-2">
          <Notice error>
            {error} {accounts.length > 0 && t('adminAccounts.previousRead')}
          </Notice>
        </div>
        {accounts.length > 0 && table}
      </>
    );
  if (accounts.length === 0)
    return (
      <EmptyState className="px-4 py-12 text-center text-sm">{t('adminAccounts.empty')}</EmptyState>
    );
  return table;
}

function PeopleView() {
  const { state, refreshUser } = useAuth();
  const t = useT();
  const [filters, setFilters] = useUserFilters();
  const [offset, setOffset] = useState(0);
  const [openId, setOpenId] = useState<string | null>(null);
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  const [density, setDensity] = useDensity();
  // Kept at the page: the list refreshes and closes the editor after an
  // erasure, and the operator still needs its result and archive keys.
  const [erasure, setErasure] = useState<{ label: string; result: ErasureResult } | null>(null);
  const filterKey = queryFromFilters(filters);
  useEffect(() => {
    setOffset(0);
    setOpenId(null);
  }, [filterKey]);
  const { accounts, total, counts, error, loading, reading, expected, refresh, changed } =
    useAccountRows(filterKey, offset, onDenied);
  const readChanged = () => {
    setOpenId(null);
    changed();
  };
  const detail = (account: AccountEntry) => (
    <AccountPanel
      account={account}
      onClose={() => setOpenId(null)}
      onErased={(result) => setErasure({ label: accountLabel(account, t), result })}
      onDone={() => {
        readChanged();
        if (account.id === state.user?.id) void refreshUser();
      }}
      onSaved={readChanged}
    />
  );
  if (denied) return <AdminRequired />;
  return (
    // The list is drawn on the page, so the page is the surface a card used to be.
    <div className="min-w-0 flex-1 overflow-y-auto bg-surface">
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <PageHeader
          oneLine
          title={t('adminAccounts.section')}
          description={t('adminAccounts.description')}
          actions={<AccountTools />}
        />
        <AdminNavigation current="users" />
        <UsersTabs current="people" />
        {erasure && (
          <div role="status" className={SUMMARY}>
            <p className="font-medium break-all">{erasure.label}</p>
            <ErasureSummary result={erasure.result} />
            <button className="ui-button ui-button-ghost mt-2" onClick={() => setErasure(null)}>
              {t('adminAccounts.dismiss')}
            </button>
          </div>
        )}
        <Toolbar
          filters={filters}
          onChange={setFilters}
          counts={counts}
          total={total}
          loading={reading}
          onRefresh={() => {
            setOpenId(null);
            refresh();
          }}
          density={density}
          onDensity={setDensity}
        />
        <div className="flex min-w-0 flex-col gap-3">
          {filters.team && (
            <p className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
              <span className="font-semibold text-foreground">
                {t('adminAccounts.teamFilter', { team: teamName(accounts, filters.team) })}
              </span>
              <button
                type="button"
                className="ui-focus-ring rounded text-accent hover:underline"
                onClick={() => setFilters((current) => ({ ...current, team: '' }))}
              >
                {t('adminAccounts.clearTeamFilter')}
              </button>
            </p>
          )}
          <Outlined
            name="admin:users"
            loading={loading}
            label={t('adminAccounts.loading')}
            outline={<UserTableOutline rows={expected} density={density} />}
          >
            <Rows
              accounts={accounts}
              error={error}
              table={
                <UserTable
                  accounts={accounts}
                  openId={openId}
                  density={density}
                  from={filterKey}
                  onToggle={(account) =>
                    setOpenId((current) => (current === account.id ? null : account.id))
                  }
                  detail={detail}
                />
              }
            />
          </Outlined>
          <Pages offset={offset} total={total ?? 0} loading={loading} onMove={setOffset} />
        </div>
      </section>
    </div>
  );
}

export default function UsersPage() {
  return (
    <Suspense fallback={null}>
      <PeopleView />
    </Suspense>
  );
}
