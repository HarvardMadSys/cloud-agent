'use client';
// Admin → Users → People: every account in one table, with its access, its
// state and the teams it is in, drawn on the page itself. The counts beside
// the search are its quick views, and the filters stay in the address bar.
import { Suspense, useCallback, useEffect, useState, type ReactNode } from 'react';
import { useAuth } from '@/components/providers/AuthProvider';
import { useT } from '@/components/providers/LocaleProvider';
import { AccountNotice } from '@/components/features/auth/AccountFrame';
import { listAccounts, type AccountEntry } from '@/lib/api/accounts';
import type { ErasureResult } from '@/lib/api/accountAdmin';
import { getErrorMessage } from '@/lib/utils/errors';
import { AdminNavigation } from '../AdminNavigation';
import { ADMIN_PAGE, AdminPageHeader } from '../AdminPageHeader';
import { HEAD_ACTIONS, PAGE_HEAD, PAGE_STACK } from '../console';
import { ErasureSummary, SUMMARY } from './AccountActions';
import { AccountPanel } from './AccountPanel';
import { AccountTools } from './AccountTools';
import { useDensity } from './density';
import { rememberAccounts } from '../accountNames';
import { accountLabel } from './naming';
import { queryFromFilters, useUserFilters, type UserFilters } from './filters';
import { SMALL_BUTTON, Toolbar } from './Toolbar';
import { Outlined } from '../outlines';
import { UserTable, UserTableOutline } from './UserTable';
import { UsersTabs } from './UsersTabs';

const PAGE_SIZE = 50;
/** Rows outlined while a view is read for the first time, and how many it has is unknown. */
const OUTLINE_ROWS = 5;

function useAccounts(filters: UserFilters, offset: number, reload: number, userId?: string) {
  const [accounts, setAccounts] = useState<AccountEntry[]>([]);
  const [answer, setAnswer] = useState<{ total: number; view: string } | null>(null);
  const [counts, setCounts] = useState<Record<string, number> | undefined>(undefined);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const { status, state, q, sort, team } = filters;
  const view = queryFromFilters(filters);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setAccounts([]);
    void listAccounts(status, offset, controller.signal, { accountStatus: state, q, sort, team })
      .then((result) => {
        if (controller.signal.aborted) return;
        setAccounts(result.accounts);
        // Names elsewhere on the page compare against these, and need no lookup.
        rememberAccounts(result.accounts);
        setAnswer({ total: result.total, view });
        setCounts(result.counts);
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setError(getErrorMessage(cause));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [status, state, q, sort, team, view, offset, reload, userId]);
  const total = answer?.total;
  // Another page of a view, or the same one again, is as long as the last answer says.
  const expected =
    answer?.view === view ? Math.max(1, Math.min(PAGE_SIZE, answer.total - offset)) : OUTLINE_ROWS;
  return { accounts, total, counts, error, loading, expected };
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
      <div className="py-2">
        <AccountNotice error>{error}</AccountNotice>
      </div>
    );
  if (accounts.length === 0)
    return (
      <p className="px-4 py-12 text-center text-sm text-secondary">{t('adminAccounts.empty')}</p>
    );
  return table;
}

function PeopleView() {
  const { state, refreshUser } = useAuth();
  const t = useT();
  const [filters, setFilters] = useUserFilters();
  const [offset, setOffset] = useState(0);
  const [openId, setOpenId] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [density, setDensity] = useDensity();
  // Kept at the page: the list refreshes and closes the editor after an
  // erasure, and the operator still needs its result and archive keys.
  const [erasure, setErasure] = useState<{ label: string; result: ErasureResult } | null>(null);
  const filterKey = queryFromFilters(filters);
  useEffect(() => {
    setOffset(0);
    setOpenId(null);
  }, [filterKey]);
  const { accounts, total, counts, error, loading, expected } = useAccounts(
    filters,
    offset,
    reload,
    state.user?.id,
  );
  const refresh = useCallback(() => {
    setOpenId(null);
    setReload((v) => v + 1);
  }, []);
  const detail = (account: AccountEntry) => (
    <AccountPanel
      account={account}
      onClose={() => setOpenId(null)}
      onErased={(result) => setErasure({ label: accountLabel(account, t), result })}
      onDone={() => {
        refresh();
        if (account.id === state.user?.id) void refreshUser();
      }}
      onSaved={refresh}
    />
  );
  return (
    // The list is drawn on the page, so the page is the surface a card used to be.
    <div className="min-w-0 flex-1 overflow-y-auto bg-surface">
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <div className={PAGE_HEAD}>
          <div className="min-w-0 flex-1 basis-80">
            <AdminPageHeader
              section={t('adminAccounts.section')}
              description={t('adminAccounts.description')}
            />
          </div>
          <div className={HEAD_ACTIONS}>
            <AccountTools />
          </div>
        </div>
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
          loading={loading}
          onRefresh={refresh}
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
