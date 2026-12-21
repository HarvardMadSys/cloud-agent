'use client';

// The product doing one task, beside the home page's headline: a 3D window that
// plays each example, the features it shows and the steps of its task. It is
// drawn in the browser only (`LandingHero`): it moves on animation frames,
// follows the pointer and the visitor's motion setting, none of which a server
// render can know, so the server sends its frame empty and the window enters
// once the page runs, as it always has.

import { useEffect, useId, type CSSProperties, type MutableRefObject } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import type { TranslationKey } from '@/lib/i18n/translate';
import { EXAMPLES, STAGES, type DemoExample, type DemoStage } from './demoScript';
import { ProductWindow } from './ProductWindow';
import { useDemoPlayer, type DemoView } from './useDemoPlayer';
import { usePrefersReducedMotion, useStage } from './useStage';
import styles from './ProductDemo.module.css';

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

// How the steps stand before the demo starts: on the first, not yet playing.
const NOT_STARTED: DemoView['flow'] = { stage: 0, duration: 0, run: 0 };
const ignore = () => undefined;

/**
 * The window frame without its contents, where the demo will stand, and its
 * features and steps as they first show, laid out but not drawn: the same
 * boxes, so nothing beside or under them moves when the demo enters. Under
 * 1101px the controls sit under the window and above the rest of the page,
 * which an empty cell would push down once they came in. Like the window
 * before its entrance, none of it is drawn, and none of it can be reached.
 */
export function LandingDemoPlaceholder() {
  return (
    <>
      <div className="min-w-0 min-[1101px]:col-start-2 min-[1101px]:row-start-1">
        <div aria-hidden="true" className={`${styles.scene} ${styles.heroScene}`} data-entering>
          <div className={styles.rig} data-entering>
            <div className={styles.app}>
              <div className={styles.top} />
              <div className={styles.grid} />
            </div>
          </div>
        </div>
      </div>
      <div
        aria-hidden="true"
        data-demo="controls-placeholder"
        className="invisible relative min-w-0 sm:mx-3 min-[1101px]:col-start-2 min-[1101px]:row-start-2"
      >
        <FeatureSwitch current={0} onChoose={ignore} />
        <FlowSteps example={EXAMPLES[0]} flow={NOT_STARTED} onPlay={ignore} />
      </div>
    </>
  );
}

/**
 * What the hero's "See it work" button reaches: `run` is set once the demo is
 * there, and `asked` remembers a press that came before, for the demo to play
 * as soon as it can.
 */
export interface DemoReplay {
  run: (() => void) | null;
  asked: boolean;
}

/** Play the demo again, or have it played once it is there. */
export function askReplay(replay: DemoReplay): void {
  if (replay.run) replay.run();
  else replay.asked = true;
}

/**
 * The demo, as the two cells of the hero's grid it fills: the window, and the
 * features and steps under it. `replay.run` is set to what the hero's "See it
 * work" button does: play the current example again, bringing it into view. A
 * press that came before the demo was there (`replay.asked`) is played now.
 */
export function LandingDemo({ replay }: { replay: MutableRefObject<DemoReplay> }) {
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

  useEffect(() => {
    const target = replay.current;
    const run = () => {
      void player.replay();
      const box = scene.current?.getBoundingClientRect();
      if (box && (box.top > window.innerHeight * 0.6 || box.bottom < 0)) {
        scene.current?.scrollIntoView({ block: 'center', behavior: calm ? 'auto' : 'smooth' });
      }
    };
    target.run = run;
    if (target.asked) {
      target.asked = false;
      run();
    }
    return () => {
      target.run = null;
    };
  }, [replay, player, scene, calm]);

  return (
    <>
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
    </>
  );
}
