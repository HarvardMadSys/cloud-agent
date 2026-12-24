'use client';
// Confirm the address people open this site at: the one required setting the deployment cannot work
// out itself. Account mail links, CSRF trusted origins and OAuth callbacks use it.
import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers/LocaleProvider';
import { getAgentAdminSettings, setAgentAdminSettings } from '@/lib/api/adminSettings';
import { getErrorMessage } from '@/lib/utils/errors';
import { AccountFrame, AccountNotice } from './AccountFrame';

const KEY = 'web_base_url';

interface Loaded {
  revision: number;
  saved: string;
}

function savedValue(values: Record<string, unknown>): string {
  const value = values[KEY];
  return typeof value === 'string' ? value.trim() : '';
}

/**
 * The saved address, else the one this page is open at. Nothing can be saved until the settings
 * have been read, so this page's origin never replaces a saved address.
 */
function useSiteAddress() {
  const [value, setValue] = useState(() => window.location.origin);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    getAgentAdminSettings(controller.signal)
      .then((snapshot) => {
        if (controller.signal.aborted) return;
        const saved = savedValue(snapshot.values);
        setLoaded({ revision: snapshot.revision, saved });
        if (saved) setValue(saved);
      })
      .catch((cause) => {
        if (!controller.signal.aborted) setError(getErrorMessage(cause));
      });
    return () => controller.abort();
  }, [attempt]);
  const retry = () => {
    setError(null);
    setAttempt((count) => count + 1);
  };
  return { value, setValue, loaded, loadError: error, retry };
}

export function SiteAddressStep({ steps, onDone }: { steps: ReactNode; onDone: () => void }) {
  const t = useT();
  const { value, setValue, loaded, loadError, retry } = useSiteAddress();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function save(event: FormEvent) {
    event.preventDefault();
    if (!loaded) return;
    const address = value.trim();
    if (loaded.saved === address) return onDone();
    setBusy(true);
    setError(null);
    try {
      await setAgentAdminSettings({ [KEY]: address }, loaded.revision);
      onDone();
    } catch (cause) {
      setError(getErrorMessage(cause));
      setBusy(false);
    }
  }
  const shownError = error ?? loadError;
  return (
    <AccountFrame
      title={t('setup.siteTitle')}
      description={t('setup.siteDescription')}
      steps={steps}
    >
      <form className="space-y-4" onSubmit={save}>
        {shownError && <AccountNotice error>{shownError}</AccountNotice>}
        {loadError && !loaded && (
          <button type="button" className="ui-button ui-button-secondary w-full" onClick={retry}>
            {t('setup.siteRetry')}
          </button>
        )}
        {loaded?.saved && <AccountNotice>{t('setup.siteSaved')}</AccountNotice>}
        <FormField
          label={t('setup.siteUrl')}
          about={t('setup.siteAbout')}
          hint={t('setup.siteHint')}
        >
          <input
            id="web-base-url"
            className="ui-input w-full font-mono"
            type="url"
            inputMode="url"
            autoComplete="url"
            autoCapitalize="none"
            spellCheck={false}
            required
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
        </FormField>
        <button className="ui-button ui-button-primary w-full" disabled={busy || !loaded}>
          {busy ? t('account.saving') : loaded ? t('setup.siteSave') : t('setup.siteLoading')}
        </button>
        <button
          type="button"
          className="ui-button ui-button-secondary w-full"
          disabled={busy}
          onClick={onDone}
        >
          {t('setup.siteSkip')}
        </button>
      </form>
    </AccountFrame>
  );
}
