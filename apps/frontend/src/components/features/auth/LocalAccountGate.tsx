'use client';
import type { ReactNode } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { useAuthConfig } from './useAuthConfig';
import { AccountFrame, AccountNotice } from './AccountFrame';

export function LocalAccountGate({ children }: { children: ReactNode }) {
  const { config, error, retry } = useAuthConfig();
  const t = useT();
  if (error)
    return (
      <AccountFrame title={t('account.unavailable')}>
        <AccountNotice error>{error}</AccountNotice>
        <button className="ui-button ui-button-secondary" onClick={retry}>
          {t('common.retry')}
        </button>
      </AccountFrame>
    );
  if (!config)
    return (
      <AccountFrame title={t('account.login')}>
        <p role="status">{t('common.loading')}</p>
      </AccountFrame>
    );
  return <>{children}</>;
}
