'use client';

import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { fadeAllowed, UI_DURATION_EXIT_MS } from '@/lib/motion';

/** A load answered within this shows no outline at all. */
export const SKELETON_DELAY_MS = 150;
/**
 * A task shows none for this long: its title and the place to type are drawn at once, and its
 * conversation takes two reads.
 */
export const TASK_SKELETON_DELAY_MS = 300;
/** An outline once shown stays at least this long, so it never flashes. */
export const SKELETON_HOLD_MS = 300;

/**
 * `waiting`: loading, and too early to draw an outline. `shown`: the outline
 * is drawn. `leaving`: what was loading is here and the outline is fading out.
 * `gone`: there is nothing to draw but the content.
 */
export type SkeletonPhase = 'waiting' | 'shown' | 'leaving' | 'gone';

interface Run {
  /** What is loading: another key is another load, and starts over. */
  key: string;
  phase: SkeletonPhase;
  /** When this phase began. */
  since: number;
  /** Whether the outline was on screen before this component was. */
  carried: boolean;
}

/**
 * The load under way, for the component that takes its place in the same
 * update. A page that is drawn before its route has answered mounts again when
 * it does, and the outline goes on from where it was instead of starting a
 * second wait.
 */
let current: Run | null = null;

const begin = (key: string): Run => ({ key, phase: 'waiting', since: Date.now(), carried: false });
const gone = (key: string): Run => ({ key, phase: 'gone', since: 0, carried: false });

/** Where the browser cannot fade there is no exit to draw, so nothing is held for one. */
function fades(): boolean {
  return typeof document !== 'undefined' && fadeAllowed(document.documentElement);
}

/** The step a phase takes by itself, and how long after it began. */
function next(
  run: Run,
  loading: boolean,
  delay: number,
): { phase: SkeletonPhase; after: number } | null {
  if (run.phase === 'waiting') return { phase: 'shown', after: delay };
  if (run.phase === 'shown' && !loading)
    return fades() ? { phase: 'leaving', after: SKELETON_HOLD_MS } : { phase: 'gone', after: 0 };
  if (run.phase === 'leaving') return { phase: 'gone', after: UI_DURATION_EXIT_MS };
  return null;
}

/** What a change of `loading` or `key` makes of the run, at once. */
function changed(run: Run, loading: boolean, key: string): Run {
  if (loading && (run.key !== key || run.phase === 'leaving' || run.phase === 'gone'))
    return begin(key);
  if (!loading && run.key !== key) return gone(key);
  if (!loading && run.phase === 'waiting') return gone(key);
  if (!loading && run.phase === 'shown' && !fades()) return gone(key);
  return run;
}

/**
 * When to draw the outline of something that is loading: a load that answers
 * quickly shows none, and one that is shown stays long enough to be seen and
 * then fades out over the content. `key` names what is loading; under another
 * key the wait starts over, and so leaving a page cancels its outline. A
 * component that mounts with the key of one on screen carries its run on.
 *
 * `loading` itself is not delayed: say it to assistive technology at once.
 */
export function useSkeleton(
  loading: boolean,
  key: string,
  delay = SKELETON_DELAY_MS,
): { phase: SkeletonPhase; carried: boolean } {
  const [stored, setRun] = useState<Run>(() => {
    if (!loading) return gone(key);
    return current?.key === key ? { ...current, carried: current.phase === 'shown' } : begin(key);
  });
  const run = changed(stored, loading, key);
  if (run !== stored) setRun(run);

  const latest = useRef(run);
  useLayoutEffect(() => {
    // Only a load still under way is handed on: a section that opens after it waits for its own.
    if (loading) current = run;
    else if (current === latest.current) current = null;
    latest.current = run;
  }, [run, loading]);
  const mounted = useRef(false);
  useLayoutEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      // What takes its place mounts in the same update. A load that nothing carried on is over.
      queueMicrotask(() => {
        if (!mounted.current && current === latest.current) current = null;
      });
    };
  }, []);

  useEffect(() => {
    const step = next(run, loading, delay);
    if (!step) return undefined;
    const timer = setTimeout(
      () => setRun({ ...run, phase: step.phase, since: Date.now() }),
      Math.max(0, step.after - (Date.now() - run.since)),
    );
    return () => clearTimeout(timer);
  }, [run, loading, delay]);

  return { phase: run.phase, carried: run.carried };
}
