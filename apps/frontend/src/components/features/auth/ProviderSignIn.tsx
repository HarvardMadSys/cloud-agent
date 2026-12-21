'use client';
// Continue with the deployment's identity provider, on the sign-in and sign-up
// pages. The browser goes to the provider's page, which signs the person in
// there and sends them back to `/sign-in/provider` (ProviderCallback). An
// account the provider vouches for that has none here yet is created then, so
// the notice under the button says that continuing accepts the Terms: it is
// the agreement the server records.
import Link from 'next/link';
import { useState } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { startProviderSignIn, type SignInProvider } from '@/lib/api/accounts';
import { failure, say, type Message, type TranslationKey } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { departure } from '@/lib/utils/tripReturn';
import { leaveFor } from '../agents/githubAccess';
import { AccountNotice } from './AccountFrame';
import { rememberProviderTrip } from './providerTrip';

const TERMS_LINK = 'ui-focus-ring rounded-sm font-medium text-accent hover:underline';
/**
 * Beside the deployment's own form: a small line, not a button, so the form
 * stays the way in. It takes the accent colour of the page's other links and,
 * unlike them, is underlined all the time, because muted grey text read as a
 * caption rather than something to press (#1679).
 */
const QUIET_CHOICE =
  'ui-focus-ring rounded-sm text-[13px] font-medium text-accent underline underline-offset-2 hover:text-accent-hover disabled:opacity-60';

/** Off to the provider's page, noting where to land once signed in. */
function useProviderSignInStart(name: string, kind: 'sign_in' | 'again') {
  const [leaving, setLeaving] = useState(false);
  const [error, setError] = useState<Message | null>(null);
  async function start(returnTo: string) {
    setLeaving(true);
    setError(null);
    try {
      const trip = departure(await startProviderSignIn());
      if (!trip.moved) rememberProviderTrip({ kind, returnTo });
      leaveFor(trip.to);
    } catch (cause) {
      setLeaving(false);
      setError(failure(cause, 'providerSignIn.startFailed', { name }));
    }
  }
  return { leaving, error, start };
}

/**
 * Continue with the provider, and the Terms it accepts; nothing when the
 * deployment names no provider. Pages place it under their own form as a
 * small link-styled line, so that form stays the way in; `alone` makes it the page's
 * button, where no form can make an account. `returnTo` is where an account
 * with Agent use lands once signed in. `existingHint` tells someone with an
 * account here to link it instead.
 */
export function ProviderSignInChoice({
  provider,
  returnTo = '/',
  existingHint = false,
  alone = false,
}: {
  provider: SignInProvider | null | undefined;
  returnTo?: string;
  existingHint?: boolean;
  alone?: boolean;
}) {
  if (!provider) return null;
  return (
    <ProviderChoice
      provider={provider}
      returnTo={returnTo}
      existingHint={existingHint}
      alone={alone}
    />
  );
}

function ProviderChoice({
  provider,
  returnTo,
  existingHint,
  alone,
}: {
  provider: SignInProvider;
  returnTo: string;
  existingHint: boolean;
  alone: boolean;
}) {
  const t = useT();
  const { name } = provider;
  const { leaving, error, start } = useProviderSignInStart(name, 'sign_in');
  return (
    <div className={alone ? 'space-y-2' : 'space-y-1 text-center'}>
      <button
        type="button"
        className={alone ? 'ui-button ui-button-secondary w-full' : QUIET_CHOICE}
        disabled={leaving}
        onClick={() => void start(returnTo)}
      >
        {t(leaving ? 'providerSignIn.leaving' : 'providerSignIn.continue', { name })}
      </button>
      <p className="text-center text-xs leading-5 text-muted">
        {t('providerSignIn.termsBefore', { name })}{' '}
        <Link className={TERMS_LINK} href="/terms">
          {t('providerSignIn.termsLink')}
        </Link>
        {t('providerSignIn.termsAfter')}
      </p>
      {existingHint && (
        <p className="text-xs leading-5 text-muted">{t('providerSignIn.existingHint', { name })}</p>
      )}
      {error && <AccountNotice error>{say(t, error)}</AccountNotice>}
    </div>
  );
}

/**
 * Sign in again with the provider and come back to this page. An account
 * that signs in only with its provider proves a change to itself by having
 * signed in recently; the callback signs the same account in again and
 * returns here, even to `/account` for an account still waiting for approval.
 */
export function ProviderSignInAgain({ name }: { name: string }) {
  const t = useT();
  const { leaving, error, start } = useProviderSignInStart(name, 'again');
  return (
    <div className="space-y-2">
      <button
        type="button"
        className="ui-button ui-button-secondary"
        disabled={leaving}
        onClick={() => void start(window.location.pathname)}
      >
        {t(leaving ? 'providerSignIn.leaving' : 'providerSignIn.signInAgain', { name })}
      </button>
      {error && <AccountNotice error>{say(t, error)}</AccountNotice>}
    </div>
  );
}

/** The refusals of linking and unlinking, in the reader's language. */
const LINK_REFUSALS: Readonly<Record<string, TranslationKey>> = {
  last_sign_in_method: 'providerSignIn.lastMethod',
  provider_not_linked: 'providerSignIn.notLinkedNow',
  provider_already_linked: 'providerSignIn.alreadyLinked',
  sign_in_provider_unavailable: 'providerSignIn.notOffered',
};

/** Says why a link or unlink failed: a refusal above, else the server's words, else `fallback`. */
export function useProviderRefusal(fallback: TranslationKey): (cause: unknown) => string {
  const t = useT();
  return (cause) =>
    cause instanceof APIError && Object.hasOwn(LINK_REFUSALS, cause.code)
      ? t(LINK_REFUSALS[cause.code])
      : say(t, failure(cause, fallback));
}
