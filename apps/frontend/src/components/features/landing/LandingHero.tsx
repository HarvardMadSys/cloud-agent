'use client';

import { useRef, useSyncExternalStore, type ReactNode } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { askReplay, LandingDemo, LandingDemoPlaceholder, type DemoReplay } from './LandingDemo';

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
 * Above the headline, the organization that runs this deployment, linked as in
 * the app's header. A deployment whose settings name none has nothing there:
 * the sentence under the headline says what the product is.
 */
function Operator() {
  const { branding } = useSiteConfig();
  if (!branding.orgName) return null;
  return (
    <p className="mb-5 text-sm font-medium text-muted">
      {branding.orgUrl ? (
        <a
          href={branding.orgUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="ui-focus-ring rounded-sm transition-colors hover:text-foreground"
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

  // One column, centred: the words, the way in, then the product at work. The
  // headline's second sentence goes to a line of its own where both do not fit
  // on one.
  return (
    <section
      aria-labelledby="landing-title"
      className="mx-auto max-w-[1120px] px-5 pb-16 pt-8 sm:px-8 sm:pb-24 sm:pt-20"
    >
      <div className="mx-auto flex max-w-[760px] flex-col items-center text-center">
        <Operator />
        <h1
          id="landing-title"
          className="break-keep text-[clamp(38px,6.4vw,68px)] font-semibold leading-[1.04] tracking-[-0.04em] text-foreground"
        >
          {t('landing.titleLead')}
          <span className="inline-block">{t('landing.titleTail')}</span>
        </h1>
        <p className="mt-4 max-w-[54ch] text-balance text-[17px] leading-[1.55] text-muted sm:mt-6 sm:text-[19px]">
          {t('landing.lede')}
        </p>
        <div className="mt-6 flex flex-wrap items-center justify-center gap-x-2 gap-y-3 sm:mt-8">
          {actions}
          <button
            type="button"
            onClick={() => askReplay(replay.current)}
            className="ui-focus-ring inline-flex h-11 items-center gap-2 rounded-lg px-4 text-[15px] font-medium text-foreground transition-colors hover:bg-surface-hover"
          >
            <svg aria-hidden="true" width="10" height="10" viewBox="0 0 10 10">
              <path d="M2 1v8l7-4Z" fill="currentColor" />
            </svg>
            {t('landing.seeItWork')}
          </button>
        </div>
        {actionHint}
      </div>
      <div className="mt-10 sm:mt-16">
        {inBrowser ? <LandingDemo replay={replay} /> : <LandingDemoPlaceholder />}
      </div>
    </section>
  );
}
