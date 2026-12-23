'use client';
// Admin → Users → People → one account, at an address of its own: what its row
// in People opens under it, so an administrator can link to a person, and what
// the account has connected. Its Back and Close return to the People view it
// was opened from, which its `from` query names. Like People, it follows the
// administrator's language.
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useState } from 'react';
import { useAuth } from '@/components/providers/AuthProvider';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { getAccount, type ErasureResult } from '@/lib/api/accountAdmin';
import type { Translator } from '@/lib/i18n/translate';
import { getErrorMessage } from '@/lib/utils/errors';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { EmptyState } from '@/components/ui/EmptyState';
import { BackLink } from '@/components/ui/BackLink';
import { PageHeader } from '@/components/ui/PageHeader';
import { AdminNavigation } from '../../AdminNavigation';
import { ADMIN_PAGE } from '../../adminPage';
import { DETAIL_COLUMN, PAGE_STACK, DetailLines, Notice } from '../../console';
import { ErasureSummary, SUMMARY } from '../AccountActions';
import { AccountPanel } from '../AccountPanel';
import { ConnectedCredentials } from '../ConnectedCredentials';
import { peopleHref } from '../filters';
import { accountName, signInLabel } from '../naming';
import { AccountStates, AccountSummary } from '../UserTable';

/** The account as the page heads it: its name, and how it signs in with its id. */
function heading(account: AccountEntry | null, id: string, t: Translator) {
  if (!account) return { title: t('adminAccounts.section'), detail: id };
  const label = signInLabel(account);
  return {
    title: accountName(account) ?? t('adminAccounts.unnamed'),
    detail: label === account.id ? account.id : `${label} · ${account.id}`,
  };
}

function useAccount(accountId: string) {
  const [account, setAccount] = useState<AccountEntry | null>(null);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setError(null);
    getAccount(accountId, controller.signal)
      .then((found) => {
        if (!controller.signal.aborted) setAccount(found);
      })
      .catch((cause: unknown) => {
        if (controller.signal.aborted) return;
        if ((cause as { statusCode?: number }).statusCode === 404) setMissing(true);
        else setError(getErrorMessage(cause));
      });
    return () => controller.abort();
  }, [accountId, reload]);
  const refresh = useCallback(() => setReload((value) => value + 1), []);
  return { account, missing, error, refresh };
}

function AccountView() {
  const { accountId } = useParams<{ accountId: string }>();
  const { state, refreshUser } = useAuth();
  const t = useT();
  const router = useRouter();
  const back = peopleHref(useSearchParams()?.get('from') ?? '');
  const { account, missing, error, refresh } = useAccount(accountId);
  // Kept at the page: the account is read again after an erasure, and the
  // operator still needs its result and archive keys.
  const [erasure, setErasure] = useState<ErasureResult | null>(null);
  const { title, detail } = heading(account, accountId, t);
  return (
    <div className="min-w-0 flex-1 overflow-y-auto bg-surface">
      <section className={`${ADMIN_PAGE} ${PAGE_STACK}`}>
        <PageHeader
          back={<BackLink href={back}>{t('adminAccounts.back')}</BackLink>}
          title={title}
          mark={account?.is_admin && t('adminAccounts.adminBadge')}
        >
          <DetailLines states={account && <AccountStates account={account} />} id={detail} />
        </PageHeader>
        <AdminNavigation current="users" />
        {erasure && (
          <div role="status" className={SUMMARY}>
            <ErasureSummary result={erasure} />
            <button className="ui-button ui-button-ghost mt-2" onClick={() => setErasure(null)}>
              {t('adminAccounts.dismiss')}
            </button>
          </div>
        )}
        {error && <Notice error>{error}</Notice>}
        {missing && <EmptyState>{t('adminAccounts.missing')}</EmptyState>}
        {!account && !missing && !error && (
          <LoadingLine>{t('adminAccounts.loadingAccount')}</LoadingLine>
        )}
        {account && (
          <div className={DETAIL_COLUMN}>
            <AccountSummary account={account} />
            <AccountPanel
              account={account}
              onClose={() => router.push(back)}
              onErased={setErasure}
              onDone={() => {
                refresh();
                if (account.id === state.user?.id) void refreshUser();
              }}
              onSaved={refresh}
            />
            <ConnectedCredentials accountId={account.id} />
          </div>
        )}
      </section>
    </div>
  );
}

export default function AccountPage() {
  return (
    <Suspense fallback={null}>
      <AccountView />
    </Suspense>
  );
}
