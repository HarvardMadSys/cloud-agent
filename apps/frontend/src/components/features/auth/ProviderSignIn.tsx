'use client';
// Continue with the deployment's identity provider. An account it vouches for that has none here is
// created, so the notice under the button says that continuing accepts the Terms: it is the
// agreement the server records.
import Link from 'next/link';
import { useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import { startProviderSignIn, type SignInProvider } from '@/lib/api/accounts';
import { failure, say, type TranslationKey } from '@/lib/i18n/translate';
import { leaving, useAction } from '@/lib/useAction';
import { APIError } from '@/lib/utils/errors';
import { departure } from '@/lib/utils/tripReturn';
import { leaveFor } from '../agents/githubAccess';
import { ACCOUNT_LINK, AccountNotice } from './AccountFrame';
import { rememberProviderTrip } from './providerTrip';
import '@/lib/i18n/dictionaries/providerSignIn';

/** Beside the deployment's own form: a small link-like line, so the form stays the way in. */
const QUIET_CHOICE =
  'ui-focus-ring rounded-sm text-[13px] font-medium [@media(pointer:coarse)]:min-h-11';

/** Off to the provider's page, noting where to land once signed in. */
function useProviderSignInStart(name: string, kind: 'sign_in' | 'again') {
  const t = useT();
  const { busy, error, run } = useAction((cause) =>
    say(t, failure(cause, 'providerSignIn.startFailed', { name })),
  );
  const start = (returnTo: string) =>
    run(async () => {
      const trip = departure(await startProviderSignIn());
      if (!trip.moved) rememberProviderTrip({ kind, returnTo });
      leaveFor(trip.to);
      await leaving();
    });
  return { busy, error, start };
}

/**
 * Continue with the provider, and the Terms it accepts. `alone` makes it the page's button, where
 * no form can make an account. `existingHint` tells someone with an account here to link it
 * instead.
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
  const { busy, error, start } = useProviderSignInStart(name, 'sign_in');
  return (
    <div className={alone ? 'space-y-2' : 'space-y-1 text-center'}>
      <Button
        look={alone ? 'secondary' : 'link'}
        className={alone ? 'w-full' : QUIET_CHOICE}
        held={busy}
        onClick={() => void start(returnTo)}
      >
        {t(busy ? 'providerSignIn.leaving' : 'providerSignIn.continue', { name })}
      </Button>
      {/* Under a finger the link in it reaches up to the button, and not over it. */}
      <p className="text-center text-xs leading-5 text-secondary [@media(pointer:coarse)]:pt-2.5">
        {t('providerSignIn.termsBefore', { name })}{' '}
        <Link className={ACCOUNT_LINK} href="/terms">
          {t('providerSignIn.termsLink')}
        </Link>
        {t('providerSignIn.termsAfter')}
      </p>
      {existingHint && (
        <p className="text-xs leading-5 text-secondary">
          {t('providerSignIn.existingHint', { name })}
        </p>
      )}
      {error && <AccountNotice error>{error}</AccountNotice>}
    </div>
  );
}

/**
 * Sign in again with the provider and come back to this page: how an account that signs in only
 * with its provider proves a change to itself.
 */
export function ProviderSignInAgain({ name }: { name: string }) {
  const t = useT();
  const { busy, error, start } = useProviderSignInStart(name, 'again');
  return (
    <div className="space-y-2">
      <Button held={busy} onClick={() => void start(window.location.pathname)}>
        {t(busy ? 'providerSignIn.leaving' : 'providerSignIn.signInAgain', { name })}
      </Button>
      {error && <AccountNotice error>{error}</AccountNotice>}
    </div>
  );
}

const LINK_REFUSALS: Readonly<Record<string, TranslationKey>> = {
  last_sign_in_method: 'providerSignIn.lastMethod',
  sign_in_method_kept: 'security.signInMethodKept',
  provider_not_linked: 'providerSignIn.notLinkedNow',
  provider_already_linked: 'providerSignIn.alreadyLinked',
  sign_in_provider_unavailable: 'providerSignIn.notOffered',
};

/** One of `refusals`, else the server's words, else `fallback`. */
export function useRefusal(
  refusals: Readonly<Record<string, TranslationKey>>,
  fallback: TranslationKey,
): (cause: unknown) => string {
  const t = useT();
  return (cause) =>
    cause instanceof APIError && Object.hasOwn(refusals, cause.code)
      ? t(refusals[cause.code])
      : say(t, failure(cause, fallback));
}

export function useProviderRefusal(fallback: TranslationKey): (cause: unknown) => string {
  return useRefusal(LINK_REFUSALS, fallback);
}
