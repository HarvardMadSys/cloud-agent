'use client';

import { useRef, useSyncExternalStore, type ReactNode } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { askReplay, LandingDemo, LandingDemoPlaceholder, type DemoReplay } from './LandingDemo';

// The course whose teaching the agentability portrait draws on.
const COURSE_URL = 'https://cs2680.com';

const noSubscription = () => () => {};

/**
 * False on the server and while the browser hydrates what the server sent,
 * true in every render after that, so the demo is drawn by the browser alone.
 */
function useDrawnInBrowser(): boolean {
  return useSyncExternalStore(
    noSubscription,
    () => true,
    () => false,
  );
}

/**
 * Above the headline: the organization that runs this deployment, linked as in
 * the app's header, when its settings name one; otherwise what the product is.
 */
function Eyebrow() {
  const t = useT();
  const { branding } = useSiteConfig();
  if (!branding.orgName) {
    return (
      <p className="inline-flex items-center gap-2 font-mono text-xs tracking-[0.04em] text-muted">
        <i aria-hidden="true" className="h-1.5 w-1.5 rounded-[2px] bg-accent" />
        {t('landing.kicker')}
      </p>
    );
  }
  return (
    <p className="text-xs font-semibold uppercase tracking-[0.12em] text-accent sm:text-sm">
      {branding.orgUrl ? (
        <a
          href={branding.orgUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="ui-focus-ring rounded-sm transition-colors hover:text-accent-hover"
        >
          {branding.orgName}
        </a>
      ) : (
        branding.orgName
      )}
    </p>
  );
}

/**
 * The top of the home page: what agents learn and how you get better at
 * directing them, and the product doing a task that shows each.
 * `actions` are the account links, which depend on whether sign-up is open.
 *
 * The server renders the text, and the browser hydrates it (#1678); the demo
 * beside it is the browser's alone (`LandingDemo`), with an empty frame of its
 * size in its place until then. A press of "See it work" in that time is kept,
 * and the demo plays once it is there (`askReplay`).
 */
export function LandingHero({
  actions,
  actionHint,
}: {
  actions: ReactNode;
  actionHint?: ReactNode;
}) {
  const t = useT();
  const inBrowser = useDrawnInBrowser();
  const replay = useRef<DemoReplay>({ run: null, asked: false });

  // On a wide screen the text sits beside the window, centred on it rather than
  // on the window and its controls together.
  return (
    <section
      aria-labelledby="landing-title"
      className="mx-auto grid max-w-[1200px] items-center gap-x-9 gap-y-3 px-[18px] pb-8 pt-5 sm:px-7 sm:pb-12 sm:pt-12 min-[1101px]:grid-cols-[minmax(280px,0.46fr)_minmax(0,1fr)]"
    >
      <div className="pb-4 min-[1101px]:col-start-1 min-[1101px]:row-start-1 min-[1101px]:pb-0">
        <Eyebrow />
        <h1
          id="landing-title"
          className="mt-4 break-keep text-[clamp(36px,3.6vw,46px)] font-semibold leading-[1.04] tracking-[-0.045em] text-foreground"
        >
          {t('landing.titleLead')}
          <br />
          <span className="text-accent">{t('landing.titleAccent')}</span>
        </h1>
        <p className="mt-3 max-w-[42ch] text-pretty text-base leading-relaxed text-muted sm:mt-4">
          {t('landing.ledeBefore')}
          <a
            href={COURSE_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="whitespace-nowrap hover:underline focus-visible:underline"
          >
            {t('landing.ledeLink')}
          </a>
          {t('landing.ledeAfter')}
        </p>
        <div className="mt-5 flex flex-wrap gap-2.5 sm:mt-6">
          {actions}
          <button
            type="button"
            onClick={() => askReplay(replay.current)}
            className="ui-focus-ring inline-flex h-[46px] items-center gap-2 rounded-lg border border-border-strong/60 bg-surface px-4 text-sm font-medium text-foreground transition-colors hover:bg-surface-hover"
          >
            <svg aria-hidden="true" width="12" height="12" viewBox="0 0 12 12">
              <path d="M3 2v8l7-4Z" fill="currentColor" />
            </svg>
            {t('landing.seeItWork')}
          </button>
        </div>
        {actionHint}
      </div>
      {inBrowser ? <LandingDemo replay={replay} /> : <LandingDemoPlaceholder />}
    </section>
  );
}
