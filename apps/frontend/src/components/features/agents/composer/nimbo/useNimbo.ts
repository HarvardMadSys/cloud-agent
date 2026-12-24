'use client';

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type RefObject,
} from 'react';
import { motionAllowed, UI_DURATION_GENTLE_MS, UI_EASE, UI_SPRING_SNAPPY } from '@/lib/motion';
import type { NimboMood } from './NimboArt';

/** Left alone for this long, it falls asleep. */
export const SLEEPS_AFTER_MS = 45_000;
/** This many pokes, each within `POKE_GAP_MS` of the last, and it rains. */
export const POKES_TO_RAIN = 5;
const POKE_GAP_MS = 900;
const MOOD_MS = 1_800;
const RAIN_MS = 2_400;
/** After the last key, it looks at the task box for this long. */
const READS_MS = 1_500;
/** A press that moves this far picks it up. */
const PICKED_UP_PX = 6;
/** This many turns of the pointer over it, each within `STROKE_GAP_MS`, are a stroke. */
const TURNS_TO_STROKE = 3;
const STROKE_GAP_MS = 500;
/** How far its eyes move, in the units of its drawing. */
const LOOK = 3;

interface Press {
  id: number;
  x: number;
  y: number;
  held: boolean;
}

const at = (x: number, y: number) => `translate(${x}px, ${y}px)`;

/** Each poke in a row is answered by the next of these. */
function playTrick(element: HTMLElement, index: number) {
  if (!motionAllowed(element)) return;
  const timing = { duration: UI_DURATION_GENTLE_MS, easing: UI_EASE };
  if (index % 3 === 0) {
    element.animate(
      [
        { transform: 'scale(1.12, 0.84)' },
        { transform: 'translateY(-26px) scale(0.94, 1.08)', offset: 0.45 },
        { transform: 'scale(1.08, 0.9)', offset: 0.8 },
        { transform: 'none' },
      ],
      timing,
    );
  } else if (index % 3 === 1) {
    element.animate(
      [
        { transform: 'translateY(0) rotateY(0)' },
        { transform: 'translateY(-18px) rotateY(180deg)' },
        { transform: 'translateY(0) rotateY(360deg)' },
      ],
      timing,
    );
  } else {
    element.animate(
      [
        { transform: 'rotate(0)' },
        { transform: 'rotate(-13deg)' },
        { transform: 'rotate(11deg)' },
        { transform: 'rotate(-6deg)' },
        { transform: 'rotate(0)' },
      ],
      timing,
    );
  }
}

/** What Nimbo does: it looks about, sleeps, and answers a poke, a stroke and being picked up. */
export function useNimbo(taskBox: RefObject<HTMLTextAreaElement>, cheering: boolean) {
  const button = useRef<HTMLButtonElement>(null);
  /** What moves in a trick. The button stays, so the next poke does not miss it. */
  const figure = useRef<HTMLSpanElement>(null);
  const [mood, setMood] = useState<NimboMood>('calm');
  const moodTimer = useRef<number>();
  const pokes = useRef({ count: 0, last: 0, rainsUntil: 0 });
  const press = useRef<Press | null>(null);
  /** Set as it is let go, whose click is not a poke. */
  const dropped = useRef(false);
  const stroke = useRef({ x: 0, way: 0, turns: 0, last: 0 });

  const feel = useCallback((next: NimboMood, ms?: number, after: () => void = () => {}) => {
    window.clearTimeout(moodTimer.current);
    setMood(next);
    if (ms === undefined) return;
    moodTimer.current = window.setTimeout(() => {
      setMood('calm');
      after();
    }, ms);
  }, []);
  useEffect(() => () => window.clearTimeout(moodTimer.current), []);

  useEffect(() => {
    if (!cheering) return undefined;
    feel('cheering');
    if (figure.current) playTrick(figure.current, 0);
    return () => feel('calm');
  }, [cheering, feel]);

  // Where it looks is written to the element: a moving pointer must not draw the page again.
  useEffect(() => {
    let frame = 0;
    let sleep = 0;
    let readsUntil = 0;
    const look = (x: number, y: number) => {
      button.current?.style.setProperty('--ui-nimbo-look', at(x * LOOK, y * LOOK));
    };
    const stir = () => {
      window.clearTimeout(sleep);
      sleep = window.setTimeout(
        () => setMood((now) => (now === 'calm' ? 'asleep' : now)),
        SLEEPS_AFTER_MS,
      );
      setMood((now) => (now === 'asleep' ? 'calm' : now));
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
      if (event.target !== taskBox.current) return;
      readsUntil = Date.now() + READS_MS;
      look(-0.6, 0.9);
    };
    stir();
    window.addEventListener('pointermove', pointed, { passive: true });
    window.addEventListener('input', typed);
    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(sleep);
      window.removeEventListener('pointermove', pointed);
      window.removeEventListener('input', typed);
    };
  }, [taskBox]);

  const poke = useCallback(() => {
    const now = Date.now();
    // One poke too many does not cut the rain short.
    if (now < pokes.current.rainsUntil) return;
    const count = now - pokes.current.last < POKE_GAP_MS ? pokes.current.count + 1 : 1;
    pokes.current = { count, last: now, rainsUntil: 0 };
    if (count >= POKES_TO_RAIN) {
      pokes.current = { count: 0, last: 0, rainsUntil: now + RAIN_MS };
      feel('stormy', RAIN_MS, () => feel('rainbow', RAIN_MS));
      return;
    }
    feel('happy', MOOD_MS);
    if (figure.current) playTrick(figure.current, count - 1);
  }, [feel]);

  function onPointerDown(event: ReactPointerEvent<HTMLButtonElement>) {
    if (event.button !== 0) return;
    press.current = { id: event.pointerId, x: event.clientX, y: event.clientY, held: false };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  }

  function noteStroke(x: number) {
    const now = Date.now();
    const before = stroke.current;
    const way = Math.sign(x - before.x);
    if (!way) return;
    const turned = before.way !== 0 && way !== before.way;
    const turns = now - before.last > STROKE_GAP_MS ? 0 : before.turns + (turned ? 1 : 0);
    stroke.current = { x, way, turns, last: now };
    if (turns < TURNS_TO_STROKE) return;
    stroke.current.turns = 0;
    feel('happy', MOOD_MS);
  }

  function onPointerMove(event: ReactPointerEvent<HTMLButtonElement>) {
    const now = press.current;
    if (!now || now.id !== event.pointerId) {
      if (!now) noteStroke(event.clientX);
      return;
    }
    const x = event.clientX - now.x;
    const y = event.clientY - now.y;
    if (!now.held && Math.hypot(x, y) < PICKED_UP_PX) return;
    if (!now.held) feel('held');
    now.held = true;
    event.currentTarget.style.transform = at(x, y);
  }

  /** Let go, it drifts back to its seat like the cloud it is. */
  function letGo(event: ReactPointerEvent<HTMLButtonElement>) {
    const now = press.current;
    if (!now || now.id !== event.pointerId) return;
    press.current = null;
    if (!now.held) return;
    const element = event.currentTarget;
    const from = element.style.transform;
    element.style.transform = '';
    feel('happy', MOOD_MS);
    if (motionAllowed(element)) {
      element.animate([{ transform: from }, { transform: 'none' }], {
        duration: UI_DURATION_GENTLE_MS,
        easing: UI_SPRING_SNAPPY,
      });
    }
    dropped.current = true;
  }

  function onClick() {
    const afterDrop = dropped.current;
    dropped.current = false;
    if (!afterDrop) poke();
  }

  return {
    button,
    figure,
    mood,
    handlers: {
      onClick,
      onPointerDown,
      onPointerMove,
      onPointerUp: letGo,
      onPointerCancel: letGo,
    },
  };
}
