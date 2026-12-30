'use client';

// An unauthenticated visitor is sent to this app's own `/login`, outside the `(agents)` route group
// and so not behind this component.

import { Spinner } from '@/components/ui/Spinner';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { useAuth } from '@/components/providers';
import { useLocale } from '@/components/providers/LocaleProvider';
import { Button, buttonClass } from '@/components/ui/Button';
import { safeReturnTo } from '@/lib/auth/signin';
import type { TranslationKey } from '@/lib/i18n/translate';
import { ScreenMessage } from '@/components/ui/ScreenMessage';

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
    <ScreenMessage
      fill="window"
      title={t(text.title)}
      alert
      actions={
        error === 'configuration' ? (
          <SetupLink />
        ) : error === 'unavailable' ? (
          <Button look="primary" onClick={() => void retry()}>
            {t('sessionGate.tryAgain')}
          </Button>
        ) : null
      }
    >
      {t(text.body)}
    </ScreenMessage>
  );
}

function SetupLink() {
  const { t } = useLocale();
  return (
    <Link href="/setup" className={buttonClass('secondary')}>
      {t('sessionGate.setup')}
    </Link>
  );
}

function Waiting({ opening }: { opening: ReactNode }) {
  if (opening) return <>{opening}</>;
  return (
    <div className="flex min-h-dvh items-center justify-center">
      <Spinner size="lg" />
    </div>
  );
}

/**
 * `opening` where the server sent it, in the reader's language. The browser draws none of its own:
 * until that language has loaded it would be in English.
 */
function useSentOpening(signedIn: boolean, opening: ReactNode): ReactNode {
  const [sent] = useState(signedIn);
  return sent && signedIn ? opening : undefined;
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
  const signedIn = state.isAuthenticated && !state.loading;
  const sentOpening = useSentOpening(signedIn, opening);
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
      <ScreenMessage
        fill="window"
        title={t('sessionGate.signInUnavailableTitle')}
        alert
        actions={<SetupLink />}
      >
        {t('sessionGate.signInUnavailable')}
      </ScreenMessage>
    );
  }

  const signedOutNow = !state.isAuthenticated && (!state.loading || noSessionCookie === true);
  if (signedOut && !settling && signedOutNow) return <>{signedOut}</>;

  if (!signedIn || settling || !mounted) return <Waiting opening={sentOpening} />;

  return <>{children}</>;
}
