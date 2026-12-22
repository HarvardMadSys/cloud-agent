'use client';

// An unauthenticated visitor is sent to this app's own `/login`, outside the `(agents)` route group
// and so not behind this component.

import { useEffect, useRef, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { useAuth } from '@/components/providers';
import { useLocale } from '@/components/providers/LocaleProvider';
import { safeReturnTo } from '@/lib/auth/signin';
import type { TranslationKey } from '@/lib/i18n/translate';

/**
 * Set by the control plane when it cannot sign anyone in. Without it a misconfigured deployment
 * would loop: the browser would ask again forever.
 */
const SIGN_IN_ERROR_PARAM = 'sign_in_error';

const SESSION_ERRORS = {
  unavailable: { title: 'sessionGate.unavailableTitle', body: 'sessionGate.unavailable' },
  configuration: { title: 'sessionGate.brokenTitle', body: 'sessionGate.configuration' },
  invalid_response: { title: 'sessionGate.brokenTitle', body: 'sessionGate.invalidResponse' },
} as const satisfies Record<string, { title: TranslationKey; body: TranslationKey }>;

function SessionProblem({
  error,
  retry,
}: {
  error: keyof typeof SESSION_ERRORS;
  retry: () => Promise<void>;
}) {
  const { t } = useLocale();
  const text = SESSION_ERRORS[error];
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-3 px-6 text-center">
      <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">{t(text.title)}</h1>
      <p className="text-sm text-secondary" role="alert">
        {t(text.body)}
      </p>
      {error === 'configuration' && (
        <Link href="/setup" className="text-sm underline">
          {t('sessionGate.setup')}
        </Link>
      )}
      {error === 'unavailable' && (
        <button
          type="button"
          onClick={() => void retry()}
          className="rounded-lg bg-gray-900 px-4 py-2 text-sm font-medium text-white dark:bg-gray-100 dark:text-gray-900"
        >
          {t('sessionGate.tryAgain')}
        </button>
      )}
    </div>
  );
}

function Waiting({ opening }: { opening: ReactNode }) {
  if (opening) return <>{opening}</>;
  return (
    <div className="flex min-h-screen items-center justify-center">
      <div className="h-8 w-8 animate-spin rounded-full border-2 border-border border-t-accent" />
    </div>
  );
}

/**
 * `signedOut`, when given, is shown to a visitor without a session instead of going to `/login`,
 * already during the page's own session read when its request carried no session.
 * `unavailable`, when given, replaces the notice shown when the session cannot be read.
 *
 * `children` read storage and the window as they first render, so they are drawn by the browser
 * alone, after hydration. `opening`, when given, is what a signed-in reader sees until then, in the
 * server's HTML too; it must render the same on both.
 */
export function ProtectedRoute({
  children,
  signedOut,
  unavailable,
  opening,
}: {
  children: React.ReactNode;
  signedOut?: ReactNode;
  unavailable?: ReactNode;
  opening?: ReactNode;
}) {
  const { state, refreshUser, noSessionCookie } = useAuth();
  // Also waits for the reader's language, at most `SETTLE_LIMIT_MS`, so a page is not shown in
  // English first.
  const { settling, t } = useLocale();
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  // A flag, translated as it is shown: the language may land after the refusal.
  const [signInRefused, setSignInRefused] = useState(false);
  // One redirect per mount: a second would mint a second verifier, invalidating the first.
  const started = useRef(false);

  useEffect(() => {
    if (state.loading || state.error || state.isAuthenticated || started.current) return;
    if (signedOut) return;
    started.current = true;
    // Not `useSearchParams`, which would force every page under this layout behind a Suspense
    // boundary at build time.
    if (new URLSearchParams(window.location.search).has(SIGN_IN_ERROR_PARAM)) {
      setSignInRefused(true);
      return;
    }
    const returnTo = safeReturnTo(`${window.location.pathname}${window.location.search}`);
    // A full navigation: `/login` is outside this layout, and a push would mount it inside this
    // shell.
    const query = new URLSearchParams({ return_to: returnTo });
    window.location.assign(`/login?${query.toString()}`);
  }, [state.loading, state.error, state.isAuthenticated, signedOut]);

  if (state.error === 'unavailable' && unavailable) return <>{unavailable}</>;

  if (state.error) return <SessionProblem error={state.error} retry={refreshUser} />;

  if (signInRefused) {
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-2">
        <h1 className="text-xl font-semibold text-gray-900 dark:text-gray-50">
          {t('sessionGate.signInUnavailableTitle')}
        </h1>
        <p className="text-sm text-secondary" role="alert">
          {t('sessionGate.signInUnavailable')}
        </p>
        <Link href="/setup" className="text-sm underline">
          {t('sessionGate.setup')}
        </Link>
      </div>
    );
  }

  const signedOutNow = !state.isAuthenticated && (!state.loading || noSessionCookie === true);
  if (signedOut && !settling && signedOutNow) return <>{signedOut}</>;

  const signedIn = state.isAuthenticated && !state.loading;
  if (!signedIn || settling || !mounted) return <Waiting opening={signedIn && opening} />;

  return <>{children}</>;
}
