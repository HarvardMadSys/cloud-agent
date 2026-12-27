'use client';

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type PointerEvent as ReactPointerEvent,
  type RefObject,
} from 'react';
import type { NimboExtras, NimboMood } from './NimboArt';
import type { NimboHand, NimboPlay } from './play';

/** Left alone for this long, it falls asleep. */
export const SLEEPS_AFTER_MS = 45_000;
/** This many pokes, each within `POKE_GAP_MS` of the last, and it rains. */
export const POKES_TO_RAIN = 5;
const POKE_GAP_MS = 900;
const MOOD_MS = 1_800;
const RAIN_MS = 2_400;
/** After the last key, it looks at the task box for this long. */
const READS_MS = 1_500;
/** How far its eyes move, in the units of its drawing. */
const LOOK = 3;

/**
 * `createPlay` of `play.ts`: all it does under the pointer, and its tricks. Not part of the first
 * load: that file hands it over as it comes, with its reactions soon after the page, or else at
 * the first touch.
 */
let makePlay: ((hand: () => NimboHand) => NimboPlay) | undefined;
export function playCame(make: typeof makePlay) {
  makePlay = make;
}

export interface NimboRole {
  /** The box it reads along with. */
  taskBox?: RefObject<HTMLTextAreaElement>;
  /** A task is being started. */
  cheering?: boolean;
  /** How it feels when nothing happens. Calm, it falls asleep when left alone. */
  rest?: 'calm' | 'stormy' | 'asleep';
  /**
   * How it takes what happens around it (`reactions.ts`). It shows while nothing else does: the
   * reader's play, a cheer and sleep all come before it. A new one wakes it.
   */
  feels?: NimboMood;
  /** When what it feels began: a new reaction wakes it, also with the mood of the last. */
  since?: number;
  /** What it feels keeps it from falling asleep. */
  wakeful?: boolean;
  /** Told of each poke it answers, and of being picked up. */
  onPlay?: (how: 'poke' | 'held') => void;
}

/**
 * What Nimbo does: it looks about, sleeps and answers a poke. A stroke, being picked up and the
 * rest of what a hand does with it are in `play.ts`.
 */
export function useNimbo({
  taskBox,
  cheering = false,
  rest = 'calm',
  feels,
  since,
  wakeful = false,
  onPlay,
}: NimboRole) {
  const button = useRef<HTMLButtonElement>(null);
  /** What moves in a trick. The button stays, so the next poke does not miss it. */
  const figure = useRef<HTMLSpanElement>(null);
  const [mood, setMood] = useState<NimboMood>(rest);
  const moodNow = useRef(mood);
  useEffect(() => {
    moodNow.current = mood;
  }, [mood]);
  const moodTimer = useRef<number>();
  const pokes = useRef({ count: 0, last: 0, rainsUntil: 0 });
  const staysUp = useRef(wakeful);
  staysUp.current = wakeful;
  /** Wakes it, and counts the time to its sleep from now. */
  const stirs = useRef(() => {});
  useEffect(() => {
    if (feels) stirs.current();
  }, [feels, since]);

  const feel = useCallback(
    (next: NimboMood, ms?: number, after: () => void = () => {}) => {
      window.clearTimeout(moodTimer.current);
      setMood(next);
      if (ms === undefined) return;
      moodTimer.current = window.setTimeout(() => {
        setMood(rest);
        after();
      }, ms);
    },
    [rest],
  );
  useEffect(() => () => window.clearTimeout(moodTimer.current), []);

  const cheers = useRef(cheering);
  /** A cheer lasts until the task has started, nothing cuts the rain short, dizzy it is lost. */
  const minds = () =>
    !cheers.current && Date.now() >= pokes.current.rainsUntil && moodNow.current !== 'dizzy';
  // After play it is glad, unless there is something the reader has to see on its face.
  const settle = () =>
    cheers.current ? feel('cheering') : staysUp.current ? feel(rest) : feel('happy', MOOD_MS);

  const hand = useRef<NimboHand>();
  const faces = useRef<Partial<Record<NimboMood, NimboExtras>>>({});
  hand.current = { button, figure, faces, pokes, cheers, feel, settle, minds, onPlay };
  const more = useRef<NimboPlay>();
  /**
   * Does `what` with its play: at once when that has come, or else when it has. Without it, as
   * with a connection that dropped, a poke still shows on its face.
   */
  const withPlay = useRef((what: (play: NimboPlay) => void): void => {
    if (makePlay) what((more.current ??= makePlay(() => hand.current!)));
    else
      void import('./play').then(
        () => withPlay(what),
        () => {},
      );
  }).current;
  useEffect(() => () => more.current?.end(), []);

  useEffect(() => {
    cheers.current = cheering;
    if (!cheering) return undefined;
    // In the reader's hand it cheers once it is let go.
    if (!more.current?.held()) {
      feel('cheering');
      withPlay((play) => play.trick(0));
    }
    return () => {
      if (!more.current?.held()) feel(rest);
    };
  }, [cheering, feel, rest, withPlay]);

  // Where it looks is written to the element: a moving pointer must not draw the page again.
  useEffect(() => {
    let frame = 0;
    let sleep = 0;
    let readsUntil = 0;
    const look = (x: number, y: number) => {
      button.current?.style.setProperty(
        '--ui-nimbo-look',
        `translate(${x * LOOK}px, ${y * LOOK}px)`,
      );
    };
    let stirred = Date.now();
    const doze = () => {
      const left = stirred + SLEEPS_AFTER_MS - Date.now();
      if (left <= 0 && moodNow.current === 'calm' && !staysUp.current) setMood('asleep');
      // Once more, after the last stir or for a mood that has not passed yet.
      else sleep = window.setTimeout(doze, left > 0 ? left : SLEEPS_AFTER_MS);
    };
    // A moving pointer calls this at every step, so awake it only notes the time.
    const stir = () => {
      stirred = Date.now();
      if (rest === 'asleep' || moodNow.current !== 'asleep') return;
      moodNow.current = 'calm';
      setMood('calm');
      sleep = window.setTimeout(doze, SLEEPS_AFTER_MS);
    };
    const pointed = (event: PointerEvent) => {
      stir();
      if (event.pointerType !== 'mouse' || frame || Date.now() < readsUntil) return;
      const { clientX, clientY } = event;
      frame = requestAnimationFrame(() => {
        frame = 0;
        const box = button.current?.getBoundingClientRect();
        if (!box) return;
        const x = clientX - (box.left + box.width / 2);
        const y = clientY - (box.top + box.height / 2);
        const far = Math.max(60, Math.hypot(x, y));
        look(x / far, y / far);
      });
    };
    const typed = (event: Event) => {
      stir();
      if (!taskBox || event.target !== taskBox.current) return;
      readsUntil = Date.now() + READS_MS;
      look(-0.6, 0.9);
    };
    stirs.current = stir;
    if (rest === 'calm') sleep = window.setTimeout(doze, SLEEPS_AFTER_MS);
    window.addEventListener('pointermove', pointed, { passive: true });
    window.addEventListener('input', typed);
    window.addEventListener('click', stir);
    window.addEventListener('keydown', stir);
    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(sleep);
      window.removeEventListener('pointermove', pointed);
      window.removeEventListener('input', typed);
      window.removeEventListener('click', stir);
      window.removeEventListener('keydown', stir);
    };
  }, [taskBox, rest]);

  const poke = () => {
    if (!minds()) return;
    onPlay?.('poke');
    const now = Date.now();
    const gap = now - pokes.current.last;
    const count = gap < POKE_GAP_MS ? pokes.current.count + 1 : 1;
    pokes.current = { count, last: now, rainsUntil: 0 };
    if (count >= POKES_TO_RAIN) {
      pokes.current = { count: 0, last: 0, rainsUntil: now + RAIN_MS };
      const rainbow = () => feel('rainbow', RAIN_MS);
      if (rest === 'stormy') rainbow();
      else feel('stormy', RAIN_MS, rainbow);
      return;
    }
    feel('happy', MOOD_MS);
    withPlay((play) => play.poked(count - 1, gap));
  };

  // Every event of the pointer, in order, also those that came before its play had.
  const pointer = (event: ReactPointerEvent) => {
    // Held from the press itself, and timed by when it happened: its play may come later.
    if (event.type === 'pointerdown' && !event.button)
      event.currentTarget.setPointerCapture?.(event.pointerId);
    const at = Date.now();
    withPlay((play) => play.pointer(event, at));
  };

  return {
    button,
    figure,
    faces,
    mood: mood === rest && feels ? feels : mood,
    handlers: {
      // A key's click, whose `detail` is 0, never ends a drag, and the click that does is no poke.
      onClick: (event: ReactMouseEvent) => {
        if (!more.current?.dropped(event.detail !== 0)) poke();
      },
      // The caret stays in the prompt, and a phone's keyboard stays open.
      onMouseDown: (event: ReactMouseEvent) => event.preventDefault(),
      onPointerDown: pointer,
      onPointerMove: pointer,
      onPointerUp: pointer,
      onPointerCancel: pointer,
      onLostPointerCapture: pointer,
    },
  };
}
