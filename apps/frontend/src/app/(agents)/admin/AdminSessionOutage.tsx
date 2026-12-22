'use client';

import { usePathname } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';

import { useAuth } from '@/components/providers';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { accountSignInUrl } from '@/lib/auth/signin';

import { AdminNavigation, adminSectionAt } from './AdminNavigation';
import { AdminSectionLinks } from '@/components/features/admin/AdminSectionLinks';
import { ADMIN_PAGE, AdminPageHeader } from './AdminPageHeader';
import { CARD } from './shared';

/** Seconds before each automatic try: doubling at first, then every 30 seconds. */
export const RETRY_DELAYS_S = [2, 4, 8, 15, 30];

/**
 * Whether a failed session read means the service could not be reached: no
 * answer, a timeout, too many requests or a server error. Any other answer,
 * such as a 403, means the service refused this browser's session.
 */
export function unreachable(status: number | null | undefined): boolean {
  return status == null || status === 408 || status === 429 || status >= 500;
}

interface Retry {
  /** A read is under way. */
  checking: boolean;
  /** Whole seconds until the next automatic try, or null while none is planned. */
  wait: number | null;
  /** Tries since this notice appeared that ended without an answer that opens the page. */
  failures: number;
  tryNow: () => void;
}

/**
 * Reads the session again with `retry`: at once on `tryNow`, and, while
 * `automatic`, after each delay of `RETRY_DELAYS_S` in turn. Try again starts
 * the delays over.
 */
function useRetry(retry: () => Promise<void>, automatic: boolean): Retry {
  const [checking, setChecking] = useState(false);
  const [failures, setFailures] = useState(0);
  const [step, setStep] = useState(0);
  const [due, setDue] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // A read that opens the page unmounts this notice before it returns.
  const run = useCallback(
    async (manual: boolean) => {
      setChecking(true);
      setDue(null);
      await retry();
      if (!mounted.current) return;
      setChecking(false);
      setFailures((count) => count + 1);
      setStep((current) => (manual ? 0 : current + 1));
    },
    [retry],
  );

  useEffect(() => {
    if (!automatic || checking) return;
    const delay = RETRY_DELAYS_S[Math.min(step, RETRY_DELAYS_S.length - 1)] * 1000;
    setNow(Date.now());
    setDue(Date.now() + delay);
    const timer = setTimeout(() => void run(false), delay);
    return () => clearTimeout(timer);
  }, [automatic, checking, step, run]);

  useEffect(() => {
    if (due === null) return;
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(tick);
  }, [due]);

  return {
    checking,
    wait: automatic && due !== null ? Math.max(1, Math.ceil((due - now) / 1000)) : null,
    failures,
    tryNow: () => {
      if (!checking) void run(true);
    },
  };
}

function TryAgain({ retry, primary }: { retry: Retry; primary: boolean }) {
  return (
    <button
      type="button"
      onClick={retry.tryNow}
      aria-disabled={retry.checking}
      className={`ui-button ui-button-held min-h-11 ${primary ? 'ui-button-primary' : 'ui-button-secondary'}`}
    >
      Try again
    </button>
  );
}

/** What the service answered, as the notice says it. */
function answer(status: number | null | undefined): string {
  return status == null ? 'got no answer' : `failed with HTTP ${status}`;
}

function Unreachable({ status, retry }: { status: number | null | undefined; retry: Retry }) {
  const { branding } = useSiteConfig();
  return (
    <>
      <h2 className="text-base font-semibold text-foreground">Cannot reach the Agent service</h2>
      <p role="alert" className="mt-1.5 text-sm leading-6 text-secondary">
        {`The console asked the service to confirm your admin access, and the request ${answer(status)}.`}{' '}
        This is a problem with the service. You do not need to sign in again.
      </p>
      <p className="mt-3 text-sm text-foreground">
        {retry.checking
          ? 'Trying again now…'
          : retry.wait !== null
            ? `Trying again in ${retry.wait} s. The page opens when the service answers.`
            : null}
      </p>
      <p role="status" className="mt-0.5 min-h-5 text-xs text-muted">
        {retry.failures > 0 &&
          `Tried again ${retry.failures} ${retry.failures === 1 ? 'time' : 'times'}.`}
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        <TryAgain retry={retry} primary />
        {/* Only where the deployment names a status page. */}
        {branding.statusUrl && (
          <a
            href={branding.statusUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="ui-button ui-button-secondary min-h-11"
          >
            Service status
          </a>
        )}
      </div>
    </>
  );
}

function Refused({
  status,
  pathname,
  retry,
}: {
  status: number | null | undefined;
  pathname: string;
  retry: Retry;
}) {
  return (
    <>
      <h2 className="text-base font-semibold text-foreground">Session not accepted</h2>
      <p role="alert" className="mt-1.5 text-sm leading-6 text-secondary">
        The Agent service refused this browser&apos;s session (HTTP {status}), so the console cannot
        confirm your admin access. Sign in again to continue.
      </p>
      <p role="status" className="mt-0.5 min-h-5 text-xs text-secondary">
        {retry.checking ? 'Trying again now…' : null}
      </p>
      <div className="mt-4 flex flex-wrap items-center gap-3">
        {/* A full navigation: sign-in is outside this layout. */}
        <a href={accountSignInUrl(pathname)} className="ui-button ui-button-primary min-h-11">
          Sign in again
        </a>
        <TryAgain retry={retry} primary={false} />
      </div>
    </>
  );
}

/**
 * What an admin page shows when the session cannot be read: the admin
 * sections, which still lead to the other pages, and why the page waits. When
 * the service cannot be reached it reads the session again by itself, and the
 * page opens as soon as the service answers. A refused session waits for the
 * administrator to sign in again or try again.
 *
 * It is shown in place of the page, before admin access is confirmed, so it
 * reads nothing an administrator alone may read. English only, as the
 * console's other notices are.
 */
export function AdminSessionOutage() {
  const { state, retrySession } = useAuth();
  const pathname = usePathname() ?? '/admin';
  const section = adminSectionAt(pathname);
  const refused = !unreachable(state.errorStatus);
  const retry = useRetry(retrySession, !refused);
  return (
    <div lang="en" className="admin-canvas flex min-h-screen min-w-0 flex-col">
      <section className={ADMIN_PAGE}>
        <AdminPageHeader
          section={section?.label ?? 'Admin console'}
          description="This page opens once the Agent service confirms your admin access."
        />
        <AdminNavigation
          current={section?.key ?? 'notFound'}
          setupNotice={false}
          queueNotice={false}
        />
        {/* The shell and its sidebar are not shown with this notice. */}
        <AdminSectionLinks
          current={section?.key ?? null}
          layout="row"
          className="-mx-3 mt-4 border-b border-border pb-3"
        />
        <div className={`${CARD} mt-6 max-w-2xl p-5`}>
          {refused ? (
            <Refused status={state.errorStatus} pathname={pathname} retry={retry} />
          ) : (
            <Unreachable status={state.errorStatus} retry={retry} />
          )}
        </div>
      </section>
    </div>
  );
}
