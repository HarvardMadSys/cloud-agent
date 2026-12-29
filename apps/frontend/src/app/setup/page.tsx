'use client';

import Link from 'next/link';
import { useState } from 'react';

import { FormField } from '@/components/ui/FormField';
import { useDocumentTitle } from '@/components/DocumentTitle';
import ApplicationSettings from '../(agents)/admin/settings/ApplicationSettings';
import { ErrorText } from '@/components/ui/ErrorText';
import { PageHeader } from '@/components/ui/PageHeader';

export default function SetupPage() {
  useDocumentTitle({ key: 'pageTitle.setup' });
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
      <PageHeader
        title="Administrator setup"
        description="Use the recovery token supplied when this service was deployed."
      />
      {token ? (
        <>
          <div className="mt-5 flex flex-wrap items-center gap-3 text-sm">
            <button type="button" className="ui-button ui-button-secondary" onClick={lock}>
              Lock setup
            </button>
            <Link href="/login" className="ui-button ui-button-ghost">
              Go to sign-in
            </Link>
          </div>
          <ApplicationSettings
            key={attempt}
            recoveryToken={token}
            onAccessDenied={() => {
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
          <FormField
            label="Administrator recovery token"
            about="The token is kept only while this page is open. Reloading or locking setup clears it."
          >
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
          <button type="submit" className="ui-button ui-button-primary mt-4 w-full sm:w-auto">
            Unlock setup
          </button>
          {denied && (
            <ErrorText role="alert" className="mt-3 text-sm">
              The recovery token was not accepted.
            </ErrorText>
          )}
        </form>
      )}
    </main>
  );
}
