'use client';

// The product doing one task, under the home page's headline. Drawn in the browser only
// (`LandingHero`): it follows the pointer and the visitor's motion setting, which a server render
// cannot know.

import { useEffect, type CSSProperties, type MutableRefObject } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import type { TranslationKey } from '@/lib/i18n/translate';
import { EXAMPLES, STAGES, type DemoExample, type DemoStage } from './demoScript';
import { ProductWindow } from './ProductWindow';
import { useDemoPlayer, type DemoView } from './useDemoPlayer';
import { usePrefersReducedMotion, useStage } from './useStage';
import styles from './ProductDemo.module.css';

const FLOW: TranslationKey[] = ['landing.flow1', 'landing.flow2', 'landing.flow3'];

function caption(example: DemoExample, stage: DemoStage): TranslationKey {
  return `landing.demo.${example.id}.caption${(stage + 1) as 1 | 2 | 3}`;
}

function flowState(stage: DemoStage, current: DemoStage) {
  if (stage < current) return 'past';
  return stage === current ? 'current' : 'next';
}

/** The steps of the task, as a player's timeline: each can be replayed. */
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
      <p
        aria-hidden="true"
        className="mt-5 min-h-[3rem] text-pretty text-center text-[15px] leading-6 text-muted sm:min-h-0"
      >
        {t(caption(example, flow.stage))}
      </p>
    </>
  );
}

const CONTROLS = 'relative mt-6 min-w-0 sm:mt-9 sm:px-1';

// How the steps stand before the demo starts: on the first, not yet playing.
const NOT_STARTED: DemoView['flow'] = { stage: 0, duration: 0, run: 0 };
const ignore = () => undefined;

/** The demo's boxes, laid out but not drawn, so nothing under them moves when it enters. */
export function LandingDemoPlaceholder() {
  return (
    <>
      <div className="min-w-0">
        <div aria-hidden="true" className={styles.scene} data-entering>
          <div className={styles.rig} data-entering>
            <div className={styles.app}>
              <div className={styles.grid} />
            </div>
          </div>
        </div>
      </div>
      <div aria-hidden="true" data-demo="controls-placeholder" className={`invisible ${CONTROLS}`}>
        <FlowSteps example={EXAMPLES[0]} flow={NOT_STARTED} onPlay={ignore} />
      </div>
    </>
  );
}

/**
 * What the hero's "See it work" button reaches. `run` is set once the demo is there; `asked`
 * remembers a press that came before.
 */
export interface DemoReplay {
  run: (() => void) | null;
  asked: boolean;
}

export function askReplay(replay: DemoReplay): void {
  if (replay.run) replay.run();
  else replay.asked = true;
}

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
    /** Brings the demo into view; whether it was out of it. */
    const reveal = () => {
      const box = scene.current?.getBoundingClientRect();
      if (!box || (box.top <= window.innerHeight * 0.6 && box.bottom >= 0)) return false;
      scene.current?.scrollIntoView({ block: 'center', behavior: calm ? 'auto' : 'smooth' });
      return true;
    };
    // Without motion a replay shows the next example, so the one not seen yet comes first.
    const run = (seen = true) => {
      const revealed = reveal();
      if (!calm || (seen && !revealed)) void player.replay();
    };
    target.run = run;
    // Asked for before the demo was there.
    if (target.asked) {
      target.asked = false;
      run(false);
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
        />
      </div>
    </>
  );
}
