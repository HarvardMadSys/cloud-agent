'use client';
// Admin → Users → People: every account, newest first. A row opens the account's own page, where
// everything about one account is decided; the applications waiting can also be ticked and decided
// together. The search, the view, the filters and the order are in the address.
import Link from 'next/link';
import { Suspense, useCallback, useMemo, useRef, useState } from 'react';
import { ListArea, ListHead, ListStale } from '@/components/features/admin/list/ListHead';
import { ListTable, type TickedRows } from '@/components/features/admin/list/ListTable';
import { ListToolbar } from '@/components/features/admin/list/ListToolbar';
import { ListWordsProvider } from '@/components/features/admin/list/listWords';
import { GearIcon } from '@/components/features/settings/icons';
import { useAuth, useSignedInAccount } from '@/components/providers/AuthProvider';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { AdminPage } from '../AdminPage';
import { useAdminView } from '../adminKept';
import { LoadMore } from '../CursorList';
import { people, type PeoplePage } from '../reads/users';
import { subjectHref } from '../settings/subjects';
import { AdminRequired } from '../shared';
import { useCursorPages, type CursorPages } from '../useCursorPages';
import { useQueryFilters } from '../useQueryFilters';
import { DecideMany } from './DecideMany';
import type { Decision } from './decideEach';
import { useDensity } from './density';
import { filtersFromQuery, queryFromFilters } from './filters';
import { useMoreWords, useUsersListWords } from './listWords';
import { accountLabel } from './naming';
import { peopleColumns } from './peopleColumns';
import { usePeopleBar } from './usePeopleBar';
import { useFocusList } from './useFocusList';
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
      href={subjectHref('sign-in')}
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
function useDecisions(view: string, waiting: boolean, list: CursorPages<PeoplePage>) {
  const t = useT();
  const { state, refreshUser } = useAuth();
  const { page, error, retry, reload } = list;
  const { accounts, gone, pick, clear } = usePicked(view, page?.accounts ?? null, list.hasMore);
  const [asked, setAsked] = useState<{ decision: Decision; accounts: AccountEntry[] } | null>(null);
  /** The rows on screen when it was decided. */
  const decided = useRef<{ page: PeoplePage | null } | null>(null);
  const { title, focusListAfter } = useFocusList(page, error !== null);
  const ask = (decision: Decision) => {
    decided.current = null;
    setAsked({ decision, accounts: [...accounts.values()] });
  };
  const ticks: TickedRows<AccountEntry> = {
    ticked: new Set(accounts.keys()),
    onTick: pick,
    name: (account) => accountLabel(account, t),
  };
  return {
    title,
    ticks: waiting ? ticks : undefined,
    selection: {
      count: accounts.size,
      note: gone > 0 ? t('adminAccounts.many.gone', { count: gone }) : undefined,
      actions: [
        {
          label: t('adminAccounts.many.approve'),
          primary: true,
          onSelect: () => ask('approve'),
        },
        { label: t('adminAccounts.many.reject'), onSelect: () => ask('reject') },
      ],
      onClear: clear,
    },
    question: asked && (
      <DecideMany
        {...asked}
        onClose={() => {
          setAsked(null);
          if (decided.current) focusListAfter(decided.current.page);
        }}
        onDecided={({ refused }) => {
          clear();
          decided.current = { page };
          (retry ?? reload)();
          if (!refused && asked.accounts.some(({ id }) => id === state.user?.id))
            void refreshUser();
        }}
      />
    ),
  };
}

const NAME = 'admin:users';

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
    name: NAME,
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
    read: page !== null || error !== null,
    density,
    onDensity: setDensity,
  });
  const { title, ticks, selection, question } = useDecisions(
    view,
    filters.status === 'pending',
    list,
  );
  const columns = useMemo(
    () => peopleColumns(t, filters.sort, density, view),
    [t, filters.sort, density, view],
  );
  // Access may be refused in the middle of a decision, whose dialog says what was done before.
  if (denied && !question) return <AdminRequired />;
  return (
    <AdminPage section="users" translated>
      <ListWordsProvider value={words}>
        <ListHead
          title={t('adminAccounts.section')}
          titleRef={title}
          beside
          actions={<SignUpRules />}
          tabs={tabs}
        />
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
            name={NAME}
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
            pages={list}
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
