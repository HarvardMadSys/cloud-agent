'use client';

// What a signed-out visitor sees at the app's root: what Cloud Agent is, the
// product doing one task, and the way in. Every other protected route still
// sends a signed-out visitor to `/login`; only the root has something to show
// before there is an account.

import Link from 'next/link';
import { useAuthOptionsState } from '@/components/features/auth/useAuthOptions';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { useT } from '@/components/providers/LocaleProvider';
import { BrandMark } from '@/components/BrandMark';
import { DeploymentFooter } from '@/components/DeploymentFooter';
import { HeaderCredit } from '@/components/ProjectCredit';
import { LandingHero } from './LandingHero';
import { AcknowledgementsSection, Claims, ClosingSection, COLUMN } from './LandingSections';

const BUTTON =
  'ui-focus-ring inline-flex h-11 items-center justify-center rounded-lg px-5 text-[15px] font-medium transition-colors';
const PRIMARY = `${BUTTON} bg-accent text-accent-foreground shadow-subtle hover:bg-accent-hover`;
const SECONDARY = `${BUTTON} border border-border-control bg-surface text-foreground hover:bg-surface-hover`;

/**
 * The way in: sign up when this deployment takes sign-ups, sign in always.
 * The hero offers one; the close of the page, with `both`, offers each.
 */
function AccountActions({
  signupOpen,
  loading = false,
  both = false,
  describedBy,
}: {
  signupOpen: boolean;
  loading?: boolean;
  both?: boolean;
  describedBy?: string;
}) {
  const t = useT();
  if (loading) {
    return (
      <span aria-hidden="true" className="inline-flex h-11 w-[104px] rounded-lg bg-surface-hover" />
    );
  }
  if (!signupOpen)
    return (
      <Link href="/login" className={PRIMARY}>
        {t('landing.signIn')}
      </Link>
    );
  return (
    <>
      <Link href="/signup" className={PRIMARY} aria-describedby={describedBy}>
        {t('landing.signUp')}
      </Link>
      {both && (
        <Link href="/login" className={SECONDARY}>
          {t('landing.signIn')}
        </Link>
      )}
    </>
  );
}

export function LandingPage() {
  const t = useT();
  const { branding } = useSiteConfig();
  const { options, loading } = useAuthOptionsState();
  const signupOpen = Boolean(options?.signup_enabled || options?.phone_signup_enabled);
  const signupHintId = signupOpen && !loading ? 'landing-signup-hint' : undefined;
  return (
    <div className="flex min-h-screen flex-col overflow-x-clip bg-surface text-foreground">
      <header className={`${COLUMN} relative z-[3] flex h-16 items-center justify-between gap-4`}>
        <div className="flex min-w-0 items-center gap-3">
          <Link
            href="/"
            className="ui-focus-ring inline-flex min-w-0 items-center gap-2.5 rounded-md text-sm font-semibold tracking-tight"
          >
            <BrandMark />
            <span className="truncate">{branding.appName}</span>
          </Link>
          <HeaderCredit />
        </div>
        <nav aria-label={t('landing.nav')} className="flex shrink-0 items-center gap-1.5">
          <Link
            href="/login"
            className="ui-focus-ring rounded-md px-2 py-2 text-sm text-muted transition-colors hover:text-foreground sm:px-3"
          >
            {t('landing.signIn')}
          </Link>
          {!loading && signupOpen && (
            <Link
              href="/signup"
              className="ui-focus-ring inline-flex h-9 items-center rounded-lg bg-accent px-3.5 text-sm font-medium text-accent-foreground transition-colors hover:bg-accent-hover"
            >
              {t('landing.signUp')}
            </Link>
          )}
        </nav>
      </header>
      <main className="flex-1">
        <LandingHero
          actions={
            <AccountActions signupOpen={signupOpen} loading={loading} describedBy={signupHintId} />
          }
          actionHint={
            signupHintId && (
              <p id={signupHintId} className="mt-4 text-[13px] leading-5 text-muted">
                {t('landing.signupHint')}
              </p>
            )
          }
        />
        <Claims />
        <ClosingSection
          actions={<AccountActions signupOpen={signupOpen} loading={loading} both />}
        />
        <AcknowledgementsSection />
      </main>
      <DeploymentFooter />
    </div>
  );
}
