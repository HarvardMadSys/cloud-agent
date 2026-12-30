'use client';
// Where the sign-in provider sends the browser back with its one-time code and our state. Both go
// to the server once. A new account that may use Agent continues to the model sign-in when one is
// offered. A refresh or Back after it worked carries on instead of resending a spent code.
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { finishProviderSignIn } from '@/lib/api/accounts';
import { listModelConnections, startModelSignIn } from '@/lib/api/modelConnections';
import type { SessionUserApi } from '@/lib/api/session';
import { announceSession } from '@/lib/auth/sessionSync';
import { failure, say, type Message, type TranslationKey } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { callbackAlreadyUsed, markCallbackUsed, rememberReturn } from '../agents/githubReturn';
import { SETTINGS_PATHS } from '@/lib/appPaths';
import { ACCOUNT_LINK_LINE, AccountFrame, AccountNotice, BackToLogin } from './AccountFrame';
import { leaveCallback, linkedAddress, takeProviderTrip, type ProviderTrip } from './providerTrip';
import '@/lib/i18n/dictionaries/providerSignIn';

/** The refusals of this flow, in the reader's language; others are shown in the server's words. */
const REFUSALS: Readonly<Record<string, TranslationKey>> = {
  provider_sign_in_expired: 'providerSignIn.expired',
  provider_sign_in_refused: 'providerSignIn.refused',
  provider_account_unavailable: 'providerSignIn.accountUnavailable',
  provider_sign_in_unavailable: 'providerSignIn.unavailable',
  sign_in_provider_unavailable: 'providerSignIn.notOffered',
  sign_in_provider_unconfigured: 'providerSignIn.notOffered',
  signup_disabled: 'providerSignIn.signupClosed',
  provider_not_linked_here: 'providerSignIn.notLinkedHere',
  provider_identity_linked: 'providerSignIn.identityLinked',
  provider_identity_in_use: 'providerSignIn.identityInUse',
  provider_identity_not_accepted: 'providerSignIn.identityNotAccepted',
  provider_identity_out_of_use: 'providerSignIn.identityOutOfUse',
  provider_already_linked: 'providerSignIn.alreadyLinked',
  account_changed: 'providerSignIn.accountChanged',
};

function refusal(cause: unknown): Message {
  if (cause instanceof APIError && Object.hasOwn(REFUSALS, cause.code)) {
    return { key: REFUSALS[cause.code] };
  }
  return failure(cause, 'providerSignIn.finishFailed');
}

type AddressProblem = 'providerSignIn.denied' | 'providerSignIn.incomplete';

/** The problem with the address, if any, before anything is sent. */
function addressProblem(
  params: { get(name: string): string | null } | null,
): AddressProblem | null {
  // Read as an outcome, never displayed as sent: anyone can write this link.
  if (params?.get('error')) return 'providerSignIn.denied';
  if (!params?.get('code') || !params.get('state')) return 'providerSignIn.incomplete';
  return null;
}

/**
 * Where a session lands, as after a password sign-in; back where it started when it signed in
 * again to confirm a change.
 */
function landing(session: SessionUserApi, trip: ProviderTrip | null): string {
  if (trip?.kind === 'again') return trip.returnTo;
  if (session.agent_access?.allowed !== true) return '/waiting-list';
  return trip?.kind === 'sign_in' ? trip.returnTo : '/';
}

/** The Account page a link started on; the settings one when this tab no longer knows. */
function accountPage(trip: ProviderTrip | null): string {
  return trip?.kind === 'link' || trip?.kind === 'again' ? trip.returnTo : SETTINGS_PATHS.account;
}

/**
 * The deployment's model sign-in for a new account, returning to `next`; null when none is offered
 * or it cannot start.
 */
async function modelSignIn(next: string): Promise<{ name: string; url: string } | null> {
  try {
    const offer = (await listModelConnections()).sign_in;
    if (!offer) return null;
    const url = await startModelSignIn();
    rememberReturn(next);
    return { name: offer.name, url };
  } catch {
    return null;
  }
}

/** Finish the trip, then leave for where it ends. `onStatus` says what happens meanwhile. */
async function finish(
  code: string,
  state: string,
  trip: ProviderTrip | null,
  onStatus: (status: Message) => void,
): Promise<void> {
  const result = await finishProviderSignIn(code, state);
  markCallbackUsed(state);
  if (result.outcome === 'linked') {
    leaveCallback(linkedAddress(accountPage(trip)));
    return;
  }
  const session = result.session;
  if (!session) {
    // Signed in without saying as whom: the app reads the session itself.
    leaveCallback('/');
    return;
  }
  announceSession(session.id);
  const next = landing(session, trip);
  const models =
    result.outcome === 'created' && session.agent_access?.allowed === true
      ? await modelSignIn(next)
      : null;
  if (models) onStatus({ key: 'modelSignIn.leaving', vars: { name: models.name } });
  leaveCallback(models?.url ?? next);
}

function CallbackFailed({ trip, error }: { trip: ProviderTrip | null; error: Message }) {
  const t = useT();
  const linking = trip?.kind === 'link';
  return (
    <AccountFrame
      title={t(linking ? 'providerSignIn.linkFailedTitle' : 'providerSignIn.failedTitle')}
    >
      <AccountNotice error>{say(t, error)}</AccountNotice>
      {linking || trip?.kind === 'again' ? (
        <Link className={ACCOUNT_LINK_LINE} href={accountPage(trip)}>
          {t('providerSignIn.backToAccount')}
        </Link>
      ) : (
        <BackToLogin />
      )}
    </AccountFrame>
  );
}

export function ProviderCallback() {
  const t = useT();
  const params = useSearchParams();
  const started = useRef(false);
  const [trip, setTrip] = useState<ProviderTrip | null>(null);
  const [status, setStatus] = useState<Message | null>(null);
  const [error, setError] = useState<Message | null>(null);
  const code = params?.get('code') ?? '';
  const state = params?.get('state') ?? '';
  const problem = addressProblem(params);

  useEffect(() => {
    // Strict Mode replays effects in development, and a state works once.
    if (started.current) return;
    started.current = true;
    const taken = takeProviderTrip();
    setTrip(taken);
    if (problem) {
      setError({ key: problem });
    } else if (callbackAlreadyUsed(state)) {
      leaveCallback(taken?.kind === 'link' || taken?.kind === 'again' ? taken.returnTo : '/');
    } else {
      finish(code, state, taken, setStatus).catch((cause: unknown) => setError(refusal(cause)));
    }
  }, [code, problem, state]);

  if (error) return <CallbackFailed trip={trip} error={error} />;
  const linking = trip?.kind === 'link';
  return (
    <AccountFrame title={t(linking ? 'security.title' : 'account.login')}>
      <p role="status" className="text-sm text-secondary">
        {status
          ? say(t, status)
          : t(linking ? 'providerSignIn.finishingLink' : 'providerSignIn.finishing')}
      </p>
    </AccountFrame>
  );
}
