'use client';
// Admin → Users → one user, at an address of its own. For an application that waits: what there is
// to decide it by, the decision, and the way to the next one. Its way back returns to the People
// view it was opened from, which its `from` query names. Like People, it follows the
// administrator's language.
import { useParams, useSearchParams } from 'next/navigation';
import {
  Suspense,
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
  type Ref,
  type RefObject,
} from 'react';
import { useAuth } from '@/components/providers/AuthProvider';
import { useT } from '@/components/providers/LocaleProvider';
import { BackLink } from '@/components/ui/BackLink';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { EmptyState } from '@/components/ui/EmptyState';
import { PageHeader } from '@/components/ui/PageHeader';
import type { AccountEntry } from '@/lib/api/accounts';
import type { ErasureResult } from '@/lib/api/accountAdmin';
import { useWidth } from '@/lib/useWidth';
import { useAdminView } from '../../adminKept';
import { ValueEditing } from '@/components/features/admin/values/ValueEditing';
import type { ValueEditor } from '@/components/features/admin/values/useValueEditor';
import { AdminPage } from '../../AdminPage';
import { DETAIL_COLUMN } from '../../console';
import { GroupOutline, Outlined } from '../../outlines';
import { ReadNotice } from '../../ReadNotice';
import { account as accountRead } from '../../reads/users';
import { AdminRequired } from '../../shared';
import { useAdminRead } from '../../useAdminRead';
import { AccessActions } from '../AccessActions';
import { AccountFacts, AccountHead, Application } from '../AccountFacts';
import { AccountHistory } from '../AccountHistory';
import { AccountUsage } from '../AccountUsage';
import { AccountValues, useAccountValues } from '../AccountValues';
import { ConnectedCredentials } from '../ConnectedCredentials';
import { mayErase, toDecide } from '../decisions';
import { RESULT_NOTE } from '../detail';
import { ErasureSummary } from '../Erasure';
import { filtersFromQuery, peopleHref } from '../filters';
import { accountName } from '../naming';
import { OwnedTeams } from '../OwnedTeams';
import { UserValueWords } from '../valueWords';
import { useFocusedTitle, useWaiting, WaitingSteps } from '../waiting';

/** The width of the page's column from which Decline and Approve access fit beside a name. */
const ROOM_BESIDE_PX = 600;

/** Whether the page's column is narrower, by a block that is as wide. */
function useNarrowColumn(block: RefObject<HTMLElement>): boolean {
  // Known in the first frame too, which has the account where it comes from the list.
  const [atFirst, setAtFirst] = useState(0);
  useLayoutEffect(() => setAtFirst(block.current?.clientWidth ?? 0), [block]);
  const width = useWidth(block) || atFirst;
  return width > 0 && width < ROOM_BESIDE_PX;
}

function Sections({
  account,
  place,
  reload,
  editor,
  onDenied,
}: {
  account: AccountEntry;
  /** The place of the buttons of the decision, where they do not fit beside the name. */
  place: ReactNode;
  /** Differs once the account may have changed. */
  reload: number;
  /** What is entered of the values that can be set here. */
  editor: ValueEditor;
  onDenied: () => void;
}) {
  return (
    <div className={DETAIL_COLUMN}>
      {place && <div className="-mb-3 flex flex-wrap items-center gap-2">{place}</div>}
      <Application account={account} onDenied={onDenied} />
      {/* Over all that is read later than the account, which would move a field under the hand. */}
      <AccountValues account={account} editor={editor} />
      {mayErase(account) && <OwnedTeams accountId={account.id} reload={reload} />}
      <div className="grid gap-x-12 gap-y-9 lg:grid-cols-2">
        <AccountFacts account={account} />
        <div className={DETAIL_COLUMN}>
          <AccountUsage accountId={account.id} onDenied={onDenied} />
          <ConnectedCredentials accountId={account.id} onDenied={onDenied} />
        </div>
      </div>
      <AccountHistory account={account} />
    </div>
  );
}

/** One account by its ID, and its place among those waiting. */
function useUser(accountId: string, from: string) {
  const [denied, setDenied] = useState(false);
  const onDenied = useCallback(() => setDenied(true), []);
  const [reload, setReload] = useState(0);
  const refresh = useCallback(() => setReload((value) => value + 1), []);
  const read = useAdminRead(useAdminView(accountRead, accountId), reload, onDenied);
  const answered = read.data?.account ?? null;
  const missing = read.data !== null && answered === null;
  // Until it is read, only where the reader came from says whether it waits.
  const mayWait = answered ? toDecide(answered) : filtersFromQuery(from).status === 'pending';
  const waiting = useWaiting(accountId, from, mayWait, onDenied);
  const account = answered ?? (missing ? null : waiting.listed);
  return { account, missing, read, mayWait, waiting, reload, refresh, denied, onDenied };
}
type User = ReturnType<typeof useUser>;

function UserHead({
  user: { account, missing, waiting },
  from,
  own,
  titleRef,
  place,
}: {
  user: User;
  from: string;
  own: boolean;
  titleRef: Ref<HTMLHeadingElement>;
  /** The place of the actions on the account, where they stand beside its name. */
  place: ReactNode;
}) {
  const t = useT();
  const back = (
    <div className="flex items-center justify-between gap-4">
      <BackLink href={peopleHref(from)}>{t('adminAccounts.section')}</BackLink>
      <WaitingSteps place={waiting.place} from={from} />
    </div>
  );
  if (!account)
    return (
      <PageHeader
        back={back}
        title={t(missing ? 'adminAccounts.missingTitle' : 'adminAccounts.column.user')}
      >
        {/* The line has its place before it is read, so that nothing moves. */}
        {!missing && <p className="mt-2 text-sm leading-5">&nbsp;</p>}
      </PageHeader>
    );
  return (
    <PageHeader
      back={back}
      title={accountName(account) ?? t('adminAccounts.unnamed')}
      titleRef={titleRef}
      mark={account.is_admin && <Badge>{t('adminAccounts.adminBadge')}</Badge>}
      beside
      actions={place}
    >
      <AccountHead account={account} own={own} />
    </PageHeader>
  );
}

function UserView() {
  const t = useT();
  const { accountId } = useParams<{ accountId: string }>();
  const from = useSearchParams()?.get('from') ?? '';
  const { state, refreshUser } = useAuth();
  const user = useUser(accountId, from);
  // Kept here: the account is read again after an erasure, and its result is still needed.
  const [erasure, setErasure] = useState<ErasureResult | null>(null);
  const { account, missing, read, refresh, waiting } = user;
  const { title, acted, keepFocus } = useFocusedTitle(accountId, account);
  const editor = useAccountValues({
    account,
    keep: (now) => read.replace({ account: now }),
    onSaved: refresh,
  });
  const block = useRef<HTMLDivElement>(null);
  const narrow = useNarrowColumn(block);
  const [place, setPlace] = useState<HTMLElement | null>(null);
  if (user.denied) return <AdminRequired />;

  const own = accountId === state.user?.id;
  const deciding = account !== null && toDecide(account);
  const again = () => {
    acted();
    refresh();
  };
  // In the place of the block, which nothing has to be kept free for before the account is read.
  const inBlock = deciding && narrow;
  const here = <div ref={setPlace} className="contents" />;
  const actions = account && (
    <AccessActions
      account={account}
      own={own}
      place={place}
      onDone={() => {
        if (own) void refreshUser();
        // Suspended or closed, it does not wait for a decision any more either. Something that is
        // not saved keeps the page.
        const unsaved = editor.unsaved.length + editor.leftOut.length > 0;
        if (!deciding || !waiting.decided(unsaved)) again();
      }}
      onChanged={again}
      onClosed={keepFocus}
      onErased={(result) => {
        setErasure(result);
        again();
      }}
    />
  );
  return (
    <AdminPage section="users" page={t('adminAccounts.column.user')} translated>
      <UserHead user={user} from={from} own={own} titleRef={title} place={inBlock ? null : here} />
      {actions}
      {erasure && (
        <div role="status" className={RESULT_NOTE}>
          <ErasureSummary result={erasure} />
          <Button look="ghost" className="mt-2" onClick={() => setErasure(null)}>
            {t('adminAccounts.dismiss')}
          </Button>
        </div>
      )}
      {account?.erased_at && <EmptyState>{t('adminAccounts.erasedNothing')}</EmptyState>}
      <ReadNotice translated error={read.error} stale={read.stale} onRetry={read.retry} />
      {missing && <EmptyState>{t('adminAccounts.missing')}</EmptyState>}
      <div ref={block} className="min-w-0">
        <Outlined
          name="admin:user"
          loading={account === null && !missing && !read.error}
          label={t('adminAccounts.loadingAccount')}
          outline={<GroupOutline rows={6} />}
        >
          {account && (
            <Sections
              account={account}
              place={inBlock && here}
              reload={user.reload}
              editor={editor}
              onDenied={user.onDenied}
            />
          )}
        </Outlined>
      </div>
      <ValueEditing editor={editor} takesNote />
    </AdminPage>
  );
}

export default function UserPage() {
  return (
    <Suspense fallback={null}>
      <UserValueWords>
        <UserView />
      </UserValueWords>
    </Suspense>
  );
}
