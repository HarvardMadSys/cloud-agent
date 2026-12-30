'use client';
// Confirm the address people open this site at: the one required setting the deployment cannot work
// out itself. Account mail links, CSRF trusted origins and OAuth callbacks use it.
import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import {
  changedMeanwhile,
  getConfiguration,
  saveApplicationSetting,
  SAVED_NOT_LOADED,
} from '@/lib/api/adminConfiguration';
import { useAction } from '@/lib/useAction';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { AccountFrame, AccountNotice } from './AccountFrame';

const KEY = 'web_base_url';

interface Loaded {
  revision: number;
  /** Null once a save got no answer: either address may be the saved one. */
  saved: string | null;
}

const textOf = (value: unknown) => (typeof value === 'string' ? value.trim() : '');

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
    getConfiguration(controller.signal)
      .then(({ documents }) => {
        if (controller.signal.aborted) return;
        const saved = textOf(documents.application?.settings[KEY]?.value);
        setLoaded({ revision: documents.application?.revision ?? 0, saved });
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
  return { value, setValue, loaded, setLoaded, loadError: error, retry };
}

export function SiteAddressStep({
  steps,
  onDone,
}: {
  steps: ReactNode;
  onDone: () => Promise<void>;
}) {
  const t = useT();
  const { value, setValue, loaded, setLoaded, loadError, retry } = useSiteAddress();
  const { busy, error, cause, run, clear } = useAction((failure) => {
    const theirs = changedMeanwhile(failure, KEY);
    if (!theirs) return getErrorMessage(failure);
    const address = textOf(theirs.value);
    return t(address ? 'setup.siteChanged' : 'setup.siteRemoved', {
      who: theirs.by ?? t('setup.siteSomebody'),
      address,
    });
  });
  const replaced = textOf(changedMeanwhile(cause, KEY)?.value);
  async function store(address: string, { revision }: Loaded) {
    try {
      await saveApplicationSetting(KEY, address, revision);
    } catch (failure) {
      const theirs = changedMeanwhile(failure, KEY);
      // Saving again is the answer to what this says.
      if (theirs) setLoaded({ revision: theirs.revision, saved: textOf(theirs.value) });
      else if (failure instanceof APIError && failure.code === SAVED_NOT_LOADED)
        setLoaded({ revision, saved: address });
      else if (!(failure instanceof APIError && (failure.statusCode ?? 500) < 500))
        setLoaded({ revision, saved: null });
      throw failure;
    }
  }
  function save(event: FormEvent) {
    event.preventDefault();
    if (!loaded) return;
    const address = value.trim();
    void run(async () => {
      if (loaded.saved !== address) await store(address, loaded);
      await onDone();
    });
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
          <Button className="w-full" onClick={retry}>
            {t('setup.siteRetry')}
          </Button>
        )}
        {replaced && (
          <Button
            className="w-full"
            onClick={() => {
              setValue(replaced);
              clear();
            }}
          >
            {t('setup.siteUseSaved')}
          </Button>
        )}
        {loaded?.saved && !replaced && <AccountNotice>{t('setup.siteSaved')}</AccountNotice>}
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
        <Button type="submit" look="primary" className="w-full" disabled={!loaded} busy={busy}>
          {busy ? t('account.saving') : loaded ? t('setup.siteSave') : t('setup.siteLoading')}
        </Button>
        <Button className="w-full" disabled={busy} onClick={() => void onDone()}>
          {t('setup.siteSkip')}
        </Button>
      </form>
    </AccountFrame>
  );
}
