'use client';

import { useEffect, useId, type CSSProperties, type ReactNode } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import type { TranslationKey } from '@/lib/i18n/translate';
import { EXAMPLES, STAGES, type DemoExample, type DemoStage } from './demoScript';
import { ProductWindow } from './ProductWindow';
import { useDemoPlayer, type DemoView } from './useDemoPlayer';
import { usePrefersReducedMotion, useStage } from './useStage';
import styles from './ProductDemo.module.css';

// The course whose teaching the agentability portrait draws on.
const COURSE_URL = 'https://cs2680.com';

const FLOW: TranslationKey[] = ['landing.flow1', 'landing.flow2', 'landing.flow3'];

// What the hero leads with. Each example shows one feature, and its captions
// say what that feature does at each step of the task.
const FEATURES: Record<
  DemoExample['id'],
  { title: TranslationKey; detail: TranslationKey; icon: string }
> = {
  memory: {
    title: 'landing.featureMemory',
    detail: 'landing.featureMemoryDetail',
    // A store that keeps what it is given.
    icon:
      'M4 5.5C4 4.1 6.7 3 10 3s6 1.1 6 2.5S13.3 8 10 8 4 6.9 4 5.5Zm0 0v9c0 1.4 2.7 2.5 6 2.5' +
      's6-1.1 6-2.5v-9M4 10c0 1.4 2.7 2.5 6 2.5s6-1.1 6-2.5',
  },
  agentability: {
    title: 'landing.featureAgentability',
    detail: 'landing.featureAgentabilityDetail',
    // The spark the new-task screen puts on its suggestions.
    icon: 'm10 2.5 1.9 5.6 5.6 1.9-5.6 1.9-1.9 5.6-1.9-5.6-5.6-1.9 5.6-1.9Z',
  },
};

/** What the feature an example shows does at one step of its task. */
function caption(example: DemoExample, stage: DemoStage): TranslationKey {
  return `landing.demo.${example.id}.caption${(stage + 1) as 1 | 2 | 3}`;
}

function flowState(stage: DemoStage, current: DemoStage) {
  if (stage < current) return 'past';
  return stage === current ? 'current' : 'next';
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

/** The features the examples show; choosing one plays its example. */
function FeatureSwitch({
  current,
  onChoose,
}: {
  current: number;
  onChoose: (index: number) => void;
}) {
  const t = useT();
  const id = useId();
  return (
    <div
      role="group"
      aria-label={t('landing.examplesLabel')}
      className="grid grid-cols-1 gap-2 min-[350px]:grid-cols-2"
    >
      {EXAMPLES.map((example, index) => {
        const feature = FEATURES[example.id];
        return (
          <button
            key={example.id}
            type="button"
            aria-pressed={index === current}
            aria-labelledby={`${id}-${example.id}`}
            aria-describedby={`${id}-${example.id}-detail`}
            onClick={() => onChoose(index)}
            className={`ui-focus-ring ${styles.feature}`}
          >
            <span id={`${id}-${example.id}`} className={styles.featureTitle}>
              <svg
                aria-hidden="true"
                viewBox="0 0 20 20"
                fill="none"
                stroke="currentColor"
                strokeWidth={1.6}
                strokeLinecap="round"
                strokeLinejoin="round"
              >
                <path d={feature.icon} />
              </svg>
              {t(feature.title)}
            </span>
            <span id={`${id}-${example.id}-detail`} className={styles.featureDetail}>
              {t(feature.detail)}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/** Each step can be replayed, and the current one fills while it plays. */
function FlowSteps({
  example,
  flow,
  onPlay,
}: {
  example: DemoExample;
  flow: DemoView['flow'];
  onPlay: (stage: DemoStage) => void;
}) {
  const t = useT();
  return (
    <div role="group" aria-label={t('landing.flowLabel')} className="mt-2.5">
      <div className="grid grid-cols-3 gap-2">
        {STAGES.map((stage) => {
          const state = flowState(stage, flow.stage);
          return (
            <button
              key={stage}
              type="button"
              className={`ui-focus-ring ${styles.flowStep}`}
              data-state={state}
              aria-current={state === 'current' ? 'step' : undefined}
              onClick={() => onPlay(stage)}
            >
              <span className={styles.flowNumber}>0{stage + 1}</span>
              <span className={styles.flowTitle}>{t(FLOW[stage])}</span>
              <span className="sr-only"> {t(caption(example, stage))}</span>
              <span
                key={state === 'current' ? flow.run : 'idle'}
                className={styles.flowBar}
                data-running={state === 'current' && flow.duration > 0}
                style={{ '--dur': `${flow.duration}ms` } as CSSProperties}
              />
            </button>
          );
        })}
      </div>
      <p aria-hidden="true" className="mt-2 text-[13px] leading-5 text-muted">
        {t(caption(example, flow.stage))}
      </p>
    </div>
  );
}

/**
 * The top of the home page: what agents learn and how you get better at
 * directing them, and the product doing a task that shows each.
 * `actions` are the account links, which depend on whether sign-up is open.
 */
export function LandingHero({
  actions,
  actionHint,
}: {
  actions: ReactNode;
  actionHint?: ReactNode;
}) {
  const t = useT();
  const { branding } = useSiteConfig();
  const calm = usePrefersReducedMotion();
  const { view, player, pause } = useDemoPlayer(calm);
  const { scene, rig, entering, startPose } = useStage(calm);

  // The finished task holds on screen while nobody is looking at it.
  useEffect(() => {
    const element = scene.current;
    if (!element || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(
      ([entry]) => {
        pause.current.offscreen = !entry.isIntersecting;
      },
      { threshold: 0.2 },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [scene, pause]);

  const replay = () => {
    void player.replay();
    const box = scene.current?.getBoundingClientRect();
    if (box && (box.top > window.innerHeight * 0.6 || box.bottom < 0)) {
      scene.current?.scrollIntoView({ block: 'center', behavior: calm ? 'auto' : 'smooth' });
    }
  };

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
            onClick={replay}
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
      <div className="min-w-0 min-[1101px]:col-start-2 min-[1101px]:row-start-1">
        <div
          ref={scene}
          role="group"
          aria-label={t('landing.demoLabel', { app_name: branding.appName })}
          className={`${styles.scene} ${styles.heroScene}`}
          data-entering={entering}
          data-instant={view.instant}
          data-fading={view.fading}
          onPointerEnter={(event) => {
            if (event.pointerType === 'mouse') pause.current.hover = true;
          }}
          onPointerLeave={() => {
            pause.current.hover = false;
          }}
          // The workspace's tabs hold the demo for a keyboard as a pointer does.
          onFocus={() => {
            pause.current.focus = true;
          }}
          onBlur={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget)) pause.current.focus = false;
          }}
        >
          <div className={styles.floor} />
          <div ref={rig} className={styles.rig} data-entering={entering} style={startPose}>
            <ProductWindow
              example={EXAMPLES[view.example]}
              frame={view.frame}
              instant={view.instant}
            />
          </div>
        </div>
      </div>
      <div className="relative min-w-0 sm:mx-3 min-[1101px]:col-start-2 min-[1101px]:row-start-2">
        <FeatureSwitch current={view.example} onChoose={(index) => void player.choose(index)} />
        <FlowSteps
          example={EXAMPLES[view.example]}
          flow={view.flow}
          onPlay={(stage) => void player.play(stage)}
        />
      </div>
    </section>
  );
}
