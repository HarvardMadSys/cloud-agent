'use client';

import { ErrorText } from '@/components/ui/ErrorText';
import { useState } from 'react';
import { useT } from '@/components/providers';
import { failure, say, type Message } from '@/lib/i18n/translate';
import {
  createModelAccount,
  startModelSignIn,
  type ModelConnectionList,
  type ModelSignInOffer,
} from '@/lib/api/modelConnections';
import { departure } from '@/lib/utils/tripReturn';
import { announceModelConnectionsChanged } from '../agents/composer/modelConnectionEvents';
import { leaveFor } from '../agents/githubAccess';
import { rememberReturn } from '../agents/githubReturn';
import { SettingsGroup, SettingsRow } from './layout';

/**
 * Off to the deployment's model provider to sign up or sign in there and
 * approve a key; the provider sends the owner back to the callback page, which
 * saves the connection and returns here. Where the trip started is noted
 * first, so it ends where it began: the composer keeps its own draft.
 *
 * Where the provider makes the owner's account itself (`creates_account`)
 * there is no trip: one click sets the owner up and saves the verified
 * connection here, and the models are read again, by every list that listens
 * for a change and by `onChanged`.
 */
export function ModelSignInButton({
  offer,
  onChanged,
  className = 'ui-button ui-button-primary min-h-11',
}: {
  offer: ModelSignInOffer;
  onChanged?: () => void;
  className?: string;
}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Message | null>(null);

  async function go() {
    setBusy(true);
    setError(null);
    const returnTo = `${window.location.pathname}${window.location.search}`;
    try {
      const trip = departure(await startModelSignIn());
      // A trip that must start again at another address notes nothing here.
      if (!trip.moved) rememberReturn(returnTo);
      leaveFor(trip.to);
    } catch (cause) {
      setBusy(false);
      setError(failure(cause, 'modelSignIn.startFailed'));
    }
  }

  async function setUp() {
    setBusy(true);
    setError(null);
    try {
      await createModelAccount();
    } catch (cause) {
      setError(failure(cause, 'modelSignIn.setUpFailed'));
    } finally {
      setBusy(false);
      // A failed answer may still have saved: the models are read again either way.
      announceModelConnectionsChanged();
      onChanged?.();
    }
  }

  const label = offer.creates_account
    ? t(busy ? 'modelSignIn.settingUp' : 'modelSignIn.setUp')
    : t(busy ? 'modelSignIn.leaving' : 'modelSignIn.action', { name: offer.name });

  return (
    <div className="min-w-0 space-y-2">
      {/* Marked aria-disabled while it works, not disabled: a browser takes
          focus from a disabled control, and this is the one just pressed. */}
      <button
        type="button"
        className={`${className} inline-flex max-w-full items-center whitespace-normal aria-disabled:cursor-not-allowed aria-disabled:opacity-50`}
        aria-disabled={busy}
        aria-busy={busy}
        onClick={() => {
          if (!busy) void (offer.creates_account ? setUp() : go());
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

/**
 * The Models page's offer, as one row: what signing in does, and the button. Shown while
 * the owner can add connections, is not in the middle of editing one, and the
 * server offers a provider (it stops once a connection uses that provider).
 */
export function ModelSignInCard({
  list,
  editing,
  onChanged,
}: {
  list: ModelConnectionList | null;
  editing: boolean;
  onChanged?: () => void;
}) {
  const t = useT();
  const offer = list?.configured && list.enabled && !editing ? list.sign_in : null;
  if (!offer) return null;
  return (
    <SettingsGroup>
      <SettingsRow
        description={
          offer.creates_account
            ? t('modelSignIn.setUpDescription')
            : t('modelSignIn.description', { name: offer.name })
        }
      >
        <ModelSignInButton
          offer={offer}
          onChanged={onChanged}
          className="ui-button ui-button-primary min-h-8 [@media(pointer:coarse)]:min-h-11"
        />
      </SettingsRow>
    </SettingsGroup>
  );
}
