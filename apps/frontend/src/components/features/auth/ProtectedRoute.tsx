'use client';

// An unauthenticated visitor is sent to this app's own `/login`, which names
// the app and the authority before handing them on. It used to redirect
// straight at the control plane, which meant somebody who had never seen this
// service was bounced through two redirects into a consent screen for a third
// one — indistinguishable, from the outside, from a hijack.
//
// `/login` sits outside the `(agents)` route group, so it is not behind this
// component; sending an unauthenticated visitor to a protected login page is a
// loop.

import { useEffect, useRef, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { useAuth } from '@/components/providers';
import { useLocale } from '@/components/providers/LocaleProvider';
import { safeReturnTo } from '@/lib/auth/signin';
import type { TranslationKey } from '@/lib/i18n/translate';

/**
 * Set by the control plane when it cannot sign anyone in.
 *
 * **This is what keeps a misconfigured deployment from looping.** The browser
 * cannot see the server's configuration, so the only way it learns that
 * sign-in is impossible is being told on the way back — and if it asked again
 * it would be told again, forever.
 */
const SIGN_IN_ERROR_PARAM = 'sign_in_error';

/** The heading and the reason shown for each way the session could not be read. */
const SESSION_ERRORS = {
  unavailable: { title: 'sessionGate.unavailableTitle', body: 'sessionGate.unavailable' },
  configuration: { title: 'sessionGate.brokenTitle', body: 'sessionGate.configuration' },
  invalid_response: { title: 'sessionGate.brokenTitle', body: 'sessionGate.invalidResponse' },
} as const satisfies Record<string, { title: TranslationKey; body: TranslationKey }>;

/**
 * `signedOut`, when given, is what a visitor without a session sees instead of
 * being sent to `/login`: the app's root shows its home page this way. Errors
 * and the loading state are unchanged, except that a visitor whose request for
 * the page carried no session cookie sees `signedOut` while the read of the
 * session that loading the page started is under way: that read can only find
 * nobody signed in, so it is no reason to show a spinner. Should it fail, its
 * error replaces the page (#1678).
 *
 * `unavailable`, when given, is shown in place of the notice below when the
 * session cannot be read (`unavailable`): the admin console keeps its sections
 * on screen and tries again by itself. The other errors are unchanged.
 */
export function ProtectedRoute({
  children,
  signedOut,
  unavailable,
}: {
  children: React.ReactNode;
  signedOut?: ReactNode;
  unavailable?: ReactNode;
}) {
  const { state, refreshUser, noSessionCookie } = useAuth();
  // The page also waits for the reader's language, so one who reads another
  // does not see it in English first; a load that hangs holds it for
  // `SETTLE_LIMIT_MS` at most. Only the first resolution holds it: a language
  // that lands or is chosen once the page is shown changes it in place.
  const { settling, t } = useLocale();
  const loading = state.loading || settling;
  // A flag, translated as it is shown, so that the language the reader chose
  // still applies when it lands after the refusal.
  const [signInRefused, setSignInRefused] = useState(false);
  // One redirect per mount. Without this a slow navigation lets the effect run
  // twice and mint a second verifier, invalidating the first.
  const started = useRef(false);

  useEffect(() => {
    if (state.loading || state.error || state.isAuthenticated || started.current) return;
    if (signedOut) return;
    started.current = true;
    // Read from `location` rather than `useSearchParams`, which would force
    // every page under this layout behind a Suspense boundary at build time.
    // The effect is client-only, so `location` is always the current route.
    if (new URLSearchParams(window.location.search).has(SIGN_IN_ERROR_PARAM)) {
      setSignInRefused(true);
      return;
    }
    const returnTo = safeReturnTo(`${window.location.pathname}${window.location.search}`);
    // A full navigation rather than a router push: `/login` is outside this
    // layout, and pushing it would mount the login page inside the shell that
    // is still deciding nobody is signed in.
    const query = new URLSearchParams({ return_to: returnTo });
    window.location.assign(`/login?${query.toString()}`);
  }, [state.loading, state.error, state.isAuthenticated, signedOut]);

  if (state.error === 'unavailable' && unavailable) return <>{unavailable}</>;

  if (state.error) {
    const text = SESSION_ERRORS[state.error];
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 px-6 text-center">
        <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">{t(text.title)}</h1>
        <p className="text-sm text-gray-500 dark:text-gray-400" role="alert">
          {t(text.body)}
        </p>
        {state.error === 'configuration' && (
          <Link href="/setup" className="text-sm underline">
            {t('sessionGate.setup')}
          </Link>
        )}
        {state.error === 'unavailable' && (
          <button
            type="button"
            onClick={() => void refreshUser()}
            className="rounded-lg bg-gray-900 px-4 py-2 text-sm font-medium text-white dark:bg-gray-100 dark:text-gray-900"
          >
            {t('sessionGate.tryAgain')}
          </button>
        )}
      </div>
    );
  }

  if (signInRefused) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-2">
        <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">
          {t('sessionGate.signInUnavailableTitle')}
        </h1>
        <p className="text-sm text-gray-500 dark:text-gray-400" role="alert">
          {t('sessionGate.signInUnavailable')}
        </p>
        <Link href="/setup" className="text-sm underline">
          {t('sessionGate.setup')}
        </Link>
      </div>
    );
  }

  // Even then the reader's language holds it, as it holds every page here.
  const signedOutNow = !state.isAuthenticated && (!state.loading || noSessionCookie === true);
  if (signedOut && !settling && signedOutNow) return <>{signedOut}</>;

  if (loading || !state.isAuthenticated) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <div className="h-8 w-8 animate-spin rounded-full border-2 border-border border-t-accent" />
      </div>
    );
  }

  return <>{children}</>;
}
