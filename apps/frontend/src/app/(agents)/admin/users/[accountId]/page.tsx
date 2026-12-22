'use client';
// Admin → Users → People → one account, at an address of its own: what its row
// in People opens under it, so an administrator can link to a person, and what
// the account has connected. Its Back and Close return to the People view it
// was opened from, which its `from` query names. Like People, it follows the
// administrator's language.
import Link from 'next/link';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useState } from 'react';
import { AccountNotice } from '@/components/features/auth/AccountFrame';
import { useAuth } from '@/components/providers/AuthProvider';
import { useT } from '@/components/providers/LocaleProvider';
import type { AccountEntry } from '@/lib/api/accounts';
import { getAccount, type ErasureResult } from '@/lib/api/accountAdmin';
import type { Translator } from '@/lib/i18n/translate';
import { getErrorMessage } from '@/lib/utils/errors';
import { AdminNavigation } from '../../AdminNavigation';
import { ADMIN_PAGE } from '../../AdminPageHeader';
import { ErasureSummary, SUMMARY } from '../AccountActions';
import { AccountPanel } from '../AccountPanel';
import { ConnectedCredentials } from '../ConnectedCredentials';
import { peopleHref } from '../filters';
import { accountName, signInLabel } from '../naming';
import { AccountSummary } from '../UserTable';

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
    <div className="min-w-0 flex-1 overflow-y-auto">
      <section className={ADMIN_PAGE}>
        <header>
          <h1
            lang="en"
            className="text-[12px] font-semibold uppercase tracking-[0.12em] text-accent"
          >
            Admin
          </h1>
          <p className="mt-0.5 flex flex-wrap items-center gap-2 text-xl font-semibold tracking-[-0.015em] text-foreground">
            <span className="min-w-0 break-words">{title}</span>
            {account?.is_admin && (
              <span className="rounded bg-foreground px-1.5 py-px text-[12px] font-semibold uppercase tracking-wide text-surface">
                {t('adminAccounts.adminBadge')}
              </span>
            )}
          </p>
          <p className="mt-1 break-all font-mono text-[13px] text-secondary">{detail}</p>
        </header>
        <AdminNavigation current="users" />
        <p className="mt-4">
          <Link className="ui-focus-ring rounded text-sm text-accent underline" href={back}>
            {t('adminAccounts.back')}
          </Link>
        </p>
        {erasure && (
          <div role="status" className={`${SUMMARY} mt-4`}>
            <ErasureSummary result={erasure} />
            <button className="ui-button ui-button-ghost mt-2" onClick={() => setErasure(null)}>
              {t('adminAccounts.dismiss')}
            </button>
          </div>
        )}
        {error && (
          <div className="mt-4">
            <AccountNotice error>{error}</AccountNotice>
          </div>
        )}
        {missing && <p className="mt-6 text-sm text-secondary">{t('adminAccounts.missing')}</p>}
        {!account && !missing && !error && (
          <p role="status" className="mt-6 text-sm text-muted">
            {t('adminAccounts.loadingAccount')}
          </p>
        )}
        {account && (
          <>
            <div className="mt-4 rounded-lg border border-border bg-surface p-4">
              <AccountSummary account={account} />
            </div>
            <div className="mt-4">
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
            </div>
            <div className="mt-4">
              <ConnectedCredentials accountId={account.id} />
            </div>
          </>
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
