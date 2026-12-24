'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useState } from 'react';
import { useT } from '@/components/providers';
import { failure, say, type Message, type TranslationKey } from '@/lib/i18n/translate';
import {
  createModelAccount,
  startModelSignIn,
  type ModelConnectionList,
  type ModelSignInOffer,
} from '@/lib/api/modelConnections';
import { useMountedRef } from '@/lib/useMountedRef';
import { departure } from '@/lib/utils/tripReturn';
import { announceModelConnectionsChanged } from '../agents/composer/modelConnectionEvents';
import { leaveFor } from '../agents/githubAccess';
import { rememberReturn } from '../agents/githubReturn';
import { SettingsGroup, SettingsRow } from './layout';
import type { ConnectionList } from './useConnectionList';

/**
 * Leaves for the deployment's model provider to sign in and approve a key; its callback page saves
 * the connection and returns here. Where the provider makes the account itself
 * (`creates_account`), one click saves the verified connection with no trip.
 */
export function ModelSignInButton({
  offer,
  page,
  onChanged,
  className = 'ui-button ui-button-primary',
}: {
  offer: ModelSignInOffer;
  /** The page whose list the offer is from: a press acts on that list as it is now. */
  page?: ConnectionList;
  onChanged?: () => void;
  className?: string;
}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Message | null>(null);
  const mounted = useMountedRef();

  /** Acts on the offer if it still stands; where it does not, the page takes it away. */
  async function press() {
    setBusy(true);
    setError(null);
    if (!page) return offer.creates_account ? setUp() : go();
    try {
      await page.whenRead('sign-in', async (list) => {
        if (list?.sign_in && offer.creates_account) await setUp();
        // An owner who has gone to another page is not taken from it.
        else if (list?.sign_in && mounted.current) await go();
        else setBusy(false);
      });
    } catch (cause) {
      setBusy(false);
      fail(cause, offer.creates_account ? 'modelSignIn.setUpFailed' : 'modelSignIn.startFailed');
    }
    return undefined;
  }

  function fail(cause: unknown, fallback: TranslationKey) {
    const message = failure(cause, fallback);
    setError(message);
    page?.tellElsewhere(say(t, message), cause);
  }

  async function go() {
    const returnTo = `${window.location.pathname}${window.location.search}`;
    try {
      const trip = departure(await startModelSignIn());
      // A trip that must start again at another address notes nothing here.
      if (!trip.moved) rememberReturn(returnTo);
      leaveFor(trip.to);
    } catch (cause) {
      setBusy(false);
      fail(cause, 'modelSignIn.startFailed');
    }
  }

  async function setUp() {
    try {
      await createModelAccount();
    } catch (cause) {
      fail(cause, 'modelSignIn.setUpFailed');
    } finally {
      setBusy(false);
      // A failed answer may still have saved: read the models again either way.
      announceModelConnectionsChanged();
      onChanged?.();
    }
  }

  const label = offer.creates_account
    ? t(busy ? 'modelSignIn.settingUp' : 'modelSignIn.setUp')
    : t(busy ? 'modelSignIn.leaving' : 'modelSignIn.action', { name: offer.name });

  return (
    <div className="min-w-0 space-y-2">
      {/* aria-disabled, not disabled, so the button just pressed keeps focus. */}
      <button
        type="button"
        className={`${className} inline-flex max-w-full items-center whitespace-normal aria-disabled:cursor-not-allowed aria-disabled:opacity-50`}
        aria-disabled={busy}
        aria-busy={busy}
        onClick={() => {
          if (!busy) void press();
        }}
      >
        {label}
      </button>
      {error ? (
        <ErrorText role="alert" className="text-sm">
          {say(t, error)}
        </ErrorText>
      ) : null}
    </div>
  );
}

/** The Models page's offer, while connections can be added and none is being edited. */
export function ModelSignInCard({
  list,
  editing,
  page,
  onChanged,
}: {
  list: ModelConnectionList | null;
  editing: boolean;
  page?: ConnectionList;
  onChanged?: () => void;
}) {
  const t = useT();
  const offer = list?.configured && list.enabled && !editing ? list.sign_in : null;
  if (!offer) return null;
  return (
    <SettingsGroup>
      <SettingsRow
        // One click needs no page of the provider, which is not named here.
        title={offer.creates_account ? t('modelSignIn.setUpTitle') : offer.name}
        about={
          offer.creates_account ? undefined : t('modelSignIn.description', { name: offer.name })
        }
      >
        <ModelSignInButton
          offer={offer}
          page={page}
          onChanged={onChanged}
          className="ui-button ui-button-primary"
        />
      </SettingsRow>
    </SettingsGroup>
  );
}
