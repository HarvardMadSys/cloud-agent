'use client';
import type { AuthConfig } from '@/lib/api/accounts';
import { Suspense } from 'react';
import { useAuthConfig } from '@/components/features/auth/useAuthConfig';
import { LocalLogin } from '@/components/features/auth/LocalLogin';
import { AccountNotice } from '@/components/features/auth/AccountFrame';
import { AuthFormFrame } from '@/components/features/auth/AuthFormFrame';
import { useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';

export default function LoginPageClient({
  initialConfig = null,
}: {
  initialConfig?: AuthConfig | null;
}) {
  const { config, error, retry } = useAuthConfig(initialConfig);
  const t = useT();
  if (!config)
    return (
      <AuthFormFrame title={t('account.login')}>
        {error ? (
          <>
            <AccountNotice error>{error}</AccountNotice>
            <Button onClick={retry}>{t('common.retry')}</Button>
          </>
        ) : (
          <p role="status">{t('common.loading')}</p>
        )}
      </AuthFormFrame>
    );
  return (
    <Suspense fallback={null}>
      <LocalLogin signupEnabled={config.signup_enabled} provider={config.sign_in_provider} />
    </Suspense>
  );
}
