'use client';
// Admin → Users → People: every account, newest first. A row opens the account's own page, where
// everything about one account is decided; the applications waiting can also be ticked and decided
// together. The search, the view, the filters and the order are in the address.
import Link from 'next/link';
import { Suspense, useCallback, useMemo, useState } from 'react';
import { ListArea, ListHead, ListStale } from '@/components/features/admin/list/ListHead';
import { ListTable, type TickedRows } from '@/components/features/admin/list/ListTable';
import { ListToolbar } from '@/components/features/admin/list/ListToolbar';
import { ListWordsProvider } from '@/components/features/admin/list/listWords';
import { GearIcon } from '@/components/features/settings/icons';
import { useAuth, useSignedInAccount } from '@/components/providers/AuthProvider';
import { useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import type { AccountEntry } from '@/lib/api/accounts';
import { AdminPage } from '../AdminPage';
import { useAdminView } from '../adminKept';
import { LoadMore } from '../CursorList';
import { people, type PeoplePage } from '../reads/users';
import { AdminRequired } from '../shared';
import { useCursorPages, type CursorPages } from '../useCursorPages';
import { useQueryFilters } from '../useQueryFilters';
import { DecideMany, type Decision } from './DecideMany';
import { useDensity } from './density';
import { filtersFromQuery, queryFromFilters } from './filters';
import { useMoreWords, useUsersListWords } from './listWords';
import { accountLabel } from './naming';
import { peopleColumns } from './peopleColumns';
import { usePeopleBar } from './usePeopleBar';
import { usePicked } from './usePicked';
import { useUsersTabs } from './UsersTabs';

const NO_ACCOUNTS: AccountEntry[] = [];
const keyOf = (account: AccountEntry) => account.id;

/** The rows are read by their place, so one can come twice when accounts were made meanwhile. */
function merge(previous: PeoplePage, next: PeoplePage): PeoplePage {
  const listed = new Set(previous.accounts.map(keyOf));
  return {
    ...next,
    accounts: [...previous.accounts, ...next.accounts.filter(({ id }) => !listed.has(id))],
  };
}

function SignUpRules() {
  const t = useT();
  const label = t('adminAccounts.tool.policy');
  return (
    <Link
      href="/admin/users/policy"
      aria-label={label}
      className="ui-button ui-button-secondary gap-1.5 max-[480px]:min-w-11"
    >
      <GearIcon className="h-4 w-4" />
      <span className="max-[480px]:hidden">{label}</span>
    </Link>
  );
}

/** Under the rows: how many accounts the view has, and the way to more of them. */
function End({ list, page }: { list: CursorPages<PeoplePage>; page: PeoplePage }) {
  const t = useT();
  const words = useMoreWords(t('adminAccounts.what'));
  const shown = page.accounts.length;
  if (shown === 0) return null;
  const all = t(page.total === 1 ? 'adminAccounts.totalOne' : 'adminAccounts.total', {
    count: page.total,
  });
  return (
    <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2">
      <LoadMore list={list} what="accounts" words={words} />
      <p className="text-xs tabular-nums text-muted">
        {list.hasMore ? t('adminAccounts.shownOf', { shown, total: page.total }) : all}
      </p>
    </div>
  );
}

/** The accounts ticked, and the question about them while it is open. */
function useDecisions(view: string, waiting: boolean, listed: AccountEntry[], again: () => void) {
  const t = useT();
  const { state, refreshUser } = useAuth();
  const { accounts, pick, clear } = usePicked(view, listed);
  const [asked, setAsked] = useState<{ decision: Decision; accounts: AccountEntry[] } | null>(null);
  const ask = (decision: Decision) => setAsked({ decision, accounts: [...accounts.values()] });
  const ticks: TickedRows<AccountEntry> = {
    ticked: new Set(accounts.keys()),
    onTick: pick,
    name: (account) => accountLabel(account, t),
  };
  return {
    ticks: waiting ? ticks : undefined,
    selection: {
      count: accounts.size,
      actions: (
        <>
          <Button look="primary" size="sm" onClick={() => ask('approve')}>
            {t('adminAccounts.many.approve')}
          </Button>
          <Button size="sm" onClick={() => ask('reject')}>
            {t('adminAccounts.many.reject')}
          </Button>
        </>
      ),
      onClear: clear,
    },
    question: asked && (
      <DecideMany
        {...asked}
        onClose={() => setAsked(null)}
        onDecided={() => {
          clear();
          again();
          if (asked.accounts.some(({ id }) => id === state.user?.id)) void refreshUser();
        }}
      />
    ),
  };
}

function People() {
  const t = useT();
  const words = useUsersListWords();
  const tabs = useUsersTabs('people');
  const [filters, setFilters] = useQueryFilters(filtersFromQuery, queryFromFilters);
  const [density, setDensity] = useDensity();
  const [denied, setDenied] = useState(false);
  const view = queryFromFilters(filters);
  const reader = useSignedInAccount();
  const list = useCursorPages({
    first: useAdminView(people, view, 0),
    next: (offset) => people.read(reader, view, Number(offset)),
    merge,
    onDenied: useCallback(() => setDenied(true), []),
  });
  const { page, reading, error, stale, retry, reload } = list;
  const accounts = page?.accounts ?? NO_ACCOUNTS;
  // The counts are of every account, so they stay while another view is read.
  const [counts, setCounts] = useState(page?.counts);
  if (page && page.counts !== counts) setCounts(page.counts);
  const bar = usePeopleBar({
    filters,
    onChange: setFilters,
    counts,
    accounts,
    density,
    onDensity: setDensity,
  });
  const { ticks, selection, question } = useDecisions(
    view,
    filters.status === 'pending',
    accounts,
    retry ?? reload,
  );
  const columns = useMemo(
    () => peopleColumns(t, filters.sort, density, view),
    [t, filters.sort, density, view],
  );
  if (denied) return <AdminRequired />;
  return (
    <AdminPage section="users" translated>
      <ListWordsProvider value={words}>
        <ListHead title={t('adminAccounts.section')} beside actions={<SignUpRules />} tabs={tabs} />
        <ListArea>
          <ListToolbar
            search={{
              value: filters.q,
              onChange: (q) => setFilters((current) => ({ ...current, q: q.trim() })),
              label: t('adminAccounts.search'),
              placeholder: t('adminAccounts.searchPlaceholder'),
              maxLength: 320,
            }}
            views={bar.views}
            filters={bar.filters}
            onClearFilters={bar.clear}
            onRefresh={reload}
            refreshing={reading}
            selection={selection}
          />
          {stale && page && error !== null && (
            <ListStale readAt={page.read_at} reason={error} onRetry={retry} />
          )}
          <ListTable
            name="admin:users"
            label={t('adminAccounts.view.people')}
            what={t('adminAccounts.what')}
            columns={columns}
            rowKey={keyOf}
            rows={page?.accounts ?? null}
            loading={reading}
            error={error}
            onRetry={retry}
            filtered={bar.filtered}
            onClearFilters={bar.clear}
            empty={<p>{t('adminAccounts.empty')}</p>}
            ticks={ticks}
            more={page && <End list={list} page={page} />}
          />
        </ListArea>
        {question}
      </ListWordsProvider>
    </AdminPage>
  );
}

export default function UsersPage() {
  return (
    <Suspense fallback={null}>
      <People />
    </Suspense>
  );
}
