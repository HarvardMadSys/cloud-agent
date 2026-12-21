'use client';

// The product doing one task, under the home page's headline: a window that
// plays each example, with the steps of its task and the features it shows. It is
// drawn in the browser only (`LandingHero`): it moves on animation frames,
// follows the pointer and the visitor's motion setting, none of which a server
// render can know, so the server sends its frame empty and the window enters
// once the page runs, as it always has.

import { useEffect, useId, type CSSProperties, type MutableRefObject, type ReactNode } from 'react';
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
const FEATURES: Record<DemoExample['id'], { title: TranslationKey; detail: TranslationKey }> = {
  memory: { title: 'landing.featureMemory', detail: 'landing.featureMemoryDetail' },
  agentability: {
    title: 'landing.featureAgentability',
    detail: 'landing.featureAgentabilityDetail',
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
    <div role="group" aria-label={t('landing.examplesLabel')} className={styles.features}>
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
            <span id={`${id}-${example.id}`}>{t(feature.title)}</span>
            <span id={`${id}-${example.id}-detail`} className="sr-only">
              {t(feature.detail)}
            </span>
          </button>
        );
      })}
    </div>
  );
}

/**
 * The steps of the task, under the window as a player's timeline is: each can
 * be replayed, and the current one's line fills while it plays. `aside` sits
 * at the end of the line that says what the step shows.
 */
function FlowSteps({
  example,
  flow,
  onPlay,
  aside,
}: {
  example: DemoExample;
  flow: DemoView['flow'];
  onPlay: (stage: DemoStage) => void;
  aside: ReactNode;
}) {
  const t = useT();
  return (
    <>
      <div
        role="group"
        aria-label={t('landing.flowLabel')}
        className="grid grid-cols-3 gap-1.5 sm:gap-2"
      >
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
              <span className={styles.flowTrack}>
                <span
                  key={state === 'current' ? flow.run : 'idle'}
                  className={styles.flowBar}
                  data-running={state === 'current' && flow.duration > 0}
                  style={{ '--dur': `${flow.duration}ms` } as CSSProperties}
                />
              </span>
              <span className={styles.flowTitle}>{t(FLOW[stage])}</span>
              <span className="sr-only"> {t(caption(example, stage))}</span>
            </button>
          );
        })}
      </div>
      <div className="mt-5 flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between sm:gap-8">
        <p
          aria-hidden="true"
          className="min-h-[2.75rem] text-pretty text-sm leading-[1.375rem] text-muted sm:min-h-0"
        >
          {t(caption(example, flow.stage))}
        </p>
        {aside}
      </div>
    </>
  );
}

// The timeline and the feature switch, under the window and inside its edges.
const CONTROLS = 'relative mt-6 min-w-0 sm:mt-9 sm:px-1';

// How the steps stand before the demo starts: on the first, not yet playing.
const NOT_STARTED: DemoView['flow'] = { stage: 0, duration: 0, run: 0 };
const ignore = () => undefined;

/**
 * The window frame without its contents, where the demo will stand, and its
 * features and steps as they first show, laid out but not drawn: the same
 * boxes, so nothing under them moves when the demo enters: the controls sit
 * above the rest of the page, which an empty cell would push down once they
 * came in. Like the window
 * before its entrance, none of it is drawn, and none of it can be reached.
 */
export function LandingDemoPlaceholder() {
  return (
    <>
      <div className="min-w-0">
        <div aria-hidden="true" className={styles.scene} data-entering>
          <div className={styles.rig} data-entering>
            <div className={styles.app}>
              <div className={styles.top} />
              <div className={styles.grid} />
            </div>
          </div>
        </div>
      </div>
      <div aria-hidden="true" data-demo="controls-placeholder" className={`invisible ${CONTROLS}`}>
        <FlowSteps
          example={EXAMPLES[0]}
          flow={NOT_STARTED}
          onPlay={ignore}
          aside={<FeatureSwitch current={0} onChoose={ignore} />}
        />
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
 * The demo: the window, and the steps and features under it. `replay.run` is
 * set to what the hero's "See it work" button does: play the current example
 * again, bringing it into view. A press that came before the demo was there
 * (`replay.asked`) is played now.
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
      <div className="min-w-0">
        <div
          ref={scene}
          role="group"
          aria-label={t('landing.demoLabel', { app_name: branding.appName })}
          className={styles.scene}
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
          <div ref={rig} className={styles.rig} data-entering={entering} style={startPose}>
            <ProductWindow
              example={EXAMPLES[view.example]}
              frame={view.frame}
              instant={view.instant}
            />
          </div>
        </div>
      </div>
      <div data-demo="controls" className={CONTROLS}>
        <FlowSteps
          example={EXAMPLES[view.example]}
          flow={view.flow}
          onPlay={(stage) => void player.play(stage)}
          aside={
            <FeatureSwitch current={view.example} onChoose={(index) => void player.choose(index)} />
          }
        />
      </div>
    </>
  );
}
