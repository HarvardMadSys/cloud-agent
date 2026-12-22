'use client';
// Account security for an account that cannot open Settings because it waits for approval or no
// longer has Agent use.
import Link from 'next/link';
import { useDocumentTitle } from '@/components/DocumentTitle';
import { AccountSecurity } from '@/components/features/auth/AccountSecurity';
import { LocalAccountGate } from '@/components/features/auth/LocalAccountGate';
import { useAuth, useT } from '@/components/providers';
import { accountSignInUrl } from '@/lib/auth/signin';
import { PageHeader } from '@/components/ui/PageHeader';

export default function AccountPage() {
  const t = useT();
  useDocumentTitle({ key: 'security.title' });
  const { state } = useAuth();
  return (
    <LocalAccountGate>
      <main className="mx-auto w-full max-w-2xl space-y-4 px-4 py-8">
        <PageHeader
          size="account"
          title={t('security.title')}
          description={t('security.description')}
        />
        {state.loading ? (
          <p role="status">{t('common.loading')}</p>
        ) : state.user ? (
          <AccountSecurity isAdmin={state.user.is_local_admin === true} />
        ) : (
          <Link className="ui-link" href={accountSignInUrl('/account')}>
            {t('account.login')}
          </Link>
        )}
        <Link className="block text-sm ui-link" href="/waiting-list">
          {t('security.back')}
        </Link>
      </main>
    </LocalAccountGate>
  );
}
