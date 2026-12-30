'use client';

import Link from 'next/link';
import { useState } from 'react';

import { useT } from '@/components/providers/LocaleProvider';
import { FormField } from '@/components/ui/FormField';
import { useDocumentTitle } from '@/components/ui/DocumentTitle';
import { Button, buttonClass } from '@/components/ui/Button';
import { ConfigurationSetup } from '../(agents)/admin/settings/ConfigurationSetup';
import { ErrorText } from '@/components/ui/ErrorText';
import { PageHeader } from '@/components/ui/PageHeader';
import '@/lib/i18n/dictionaries/setupRecovery';

export default function SetupPage() {
  const t = useT();
  useDocumentTitle({ key: 'setupRecovery.title' });
  const [draft, setDraft] = useState('');
  const [token, setToken] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [denied, setDenied] = useState(false);

  const lock = () => {
    setToken(null);
    setDraft('');
  };

  return (
    <main className={`mx-auto w-full px-4 py-6 sm:px-5 ${token ? 'max-w-5xl' : 'max-w-3xl'}`}>
      <PageHeader title={t('setupRecovery.title')} description={t('setupRecovery.description')} />
      {token ? (
        <>
          <div className="mt-5 flex flex-wrap items-center gap-3 text-sm">
            <Button onClick={lock}>{t('setupRecovery.lock')}</Button>
            <Link href="/login" className={buttonClass('ghost')}>
              {t('setupRecovery.signIn')}
            </Link>
          </div>
          <ConfigurationSetup
            key={attempt}
            recoveryToken={token}
            onDenied={() => {
              lock();
              setDenied(true);
            }}
          />
        </>
      ) : (
        <form
          className="ui-card mt-4 max-w-lg p-4"
          onSubmit={(event) => {
            event.preventDefault();
            if (!draft.trim()) return;
            setToken(draft.trim());
            setDraft('');
            setAttempt((previous) => previous + 1);
            setDenied(false);
          }}
        >
          <FormField label={t('setupRecovery.token')} about={t('setupRecovery.tokenAbout')}>
            <input
              id="recovery-token"
              type="password"
              required
              autoComplete="off"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              className="ui-input w-full"
            />
          </FormField>
          <Button type="submit" look="primary" className="mt-4 w-full sm:w-auto">
            {t('setupRecovery.unlock')}
          </Button>
          {denied && (
            <ErrorText role="alert" className="mt-3 text-sm">
              {t('setupRecovery.denied')}
            </ErrorText>
          )}
        </form>
      )}
    </main>
  );
}
