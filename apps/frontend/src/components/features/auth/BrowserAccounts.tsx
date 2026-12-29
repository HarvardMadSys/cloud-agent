'use client';
// The accounts signed in on this browser. The list reloads when another tab changes them or this
// one comes back into view.
import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import {
  listBrowserAccounts,
  removeBrowserAccount,
  signOutEverywhereHere,
  switchAccount,
  type BrowserAccounts as Accounts,
} from '@/lib/api/accounts';
import { announceSession, listenForSession } from '@/lib/auth/sessionSync';
import { leaving, useAction } from '@/lib/useAction';
import { clearAccountDrafts } from './accountDrafts';
import { AccountFrame, AccountNotice } from './AccountFrame';
import '@/lib/i18n/dictionaries/accountParity';

export function BrowserAccounts() {
  const t = useT();
  const [accounts, setAccounts] = useState<Accounts | null>(null);
  const { busy, error, run, fail } = useAction<string>();
  const load = useCallback(async () => {
    try {
      setAccounts(await listBrowserAccounts());
    } catch (cause) {
      fail(cause);
    }
  }, [fail]);
  useEffect(() => {
    void load();
    const reload = () => void load();
    const onVisible = () => {
      if (document.visibilityState === 'visible') reload();
    };
    const stop = listenForSession(reload);
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      stop();
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [load]);
  const full = accounts ? accounts.accounts.length >= accounts.max_accounts : false;
  return (
    <AccountFrame title={t('accounts.title')}>
      {error && <AccountNotice error>{error}</AccountNotice>}
      {!accounts ? (
        <p role="status">{t('common.loading')}</p>
      ) : (
        <ul className="space-y-2">
          {accounts.accounts.map((account) => (
            <li
              key={account.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border p-3"
            >
              <div className="min-w-0">
                <p className="break-all text-sm font-medium">
                  {account.user_name || account.label}
                </p>
                <p className="text-xs text-secondary">
                  {account.user_name ? `${account.label} · ` : ''}
                  {/* Signed out first: the account in use stays the active one when its session
                      ends elsewhere. */}
                  {!account.signed_in
                    ? t('accounts.signedOut')
                    : account.active
                      ? t('accounts.active')
                      : account.agent_access
                        ? t('accounts.ready')
                        : t('accounts.noAccess')}
                </p>
              </div>
              <div className="flex gap-2">
                {!account.active && account.signed_in && (
                  <Button
                    look="primary"
                    busy={busy === account.id}
                    held={busy !== false}
                    onClick={() =>
                      void run(async () => {
                        await switchAccount(account.id);
                        announceSession(account.id);
                        window.location.assign('/');
                        await leaving();
                      }, account.id)
                    }
                  >
                    {t('accounts.switch')}
                  </Button>
                )}
                {!account.signed_in && (
                  <Link className="ui-button ui-button-secondary" href="/login?add=1">
                    {t('account.login')}
                  </Link>
                )}
                <button
                  className="ui-button ui-button-secondary ui-button-held"
                  aria-disabled={busy !== false}
                  onClick={() =>
                    void run(async () => {
                      await removeBrowserAccount(account.id);
                      clearAccountDrafts(account.id);
                      if (account.active) announceSession(null);
                      void load();
                    })
                  }
                >
                  {t('accounts.remove')}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap gap-2">
        {full ? (
          <p className="text-xs text-secondary">
            {t('accounts.full', { count: accounts?.max_accounts ?? 5 })}
          </p>
        ) : (
          <Link className="ui-button ui-button-secondary" href="/login?add=1">
            {t('accounts.add')}
          </Link>
        )}
        {accounts && accounts.accounts.length > 0 && (
          <button
            className="ui-button ui-button-secondary ui-button-held"
            aria-disabled={busy !== false}
            onClick={() =>
              void run(async () => {
                await signOutEverywhereHere();
                for (const { id } of accounts.accounts) clearAccountDrafts(id);
                announceSession(null);
                window.location.assign('/login');
                await leaving();
              })
            }
          >
            {t('accounts.signOutAll')}
          </button>
        )}
      </div>
    </AccountFrame>
  );
}
