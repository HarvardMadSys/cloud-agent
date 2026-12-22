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
 * Leaves for the deployment's model provider to sign in and approve a key; its callback page saves
 * the connection and returns here. Where the provider makes the account itself
 * (`creates_account`), one click saves the verified connection with no trip.
 */
export function ModelSignInButton({
  offer,
  current,
  onChanged,
  className = 'ui-button ui-button-primary min-h-11',
}: {
  offer: ModelSignInOffer;
  /** Where the offer may be out of date: the list as it is now, waited for before a press acts. */
  current?: () => Promise<ModelConnectionList | null>;
  onChanged?: () => void;
  className?: string;
}) {
  const t = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Message | null>(null);

  /** Acts on the offer if it still stands; where it does not, the page takes it away. */
  async function press() {
    setBusy(true);
    setError(null);
    try {
      if (current && !(await current())?.sign_in) {
        setBusy(false);
        return;
      }
    } catch (cause) {
      setBusy(false);
      setError(failure(cause, 'modelSignIn.startFailed'));
      return;
    }
    await (offer.creates_account ? setUp() : go());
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
      setError(failure(cause, 'modelSignIn.startFailed'));
    }
  }

  async function setUp() {
    try {
      await createModelAccount();
    } catch (cause) {
      setError(failure(cause, 'modelSignIn.setUpFailed'));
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
  current,
  onChanged,
}: {
  list: ModelConnectionList | null;
  editing: boolean;
  current?: () => Promise<ModelConnectionList | null>;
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
          current={current}
          onChanged={onChanged}
          className="ui-button ui-button-primary min-h-8 [@media(pointer:coarse)]:min-h-11"
        />
      </SettingsRow>
    </SettingsGroup>
  );
}
