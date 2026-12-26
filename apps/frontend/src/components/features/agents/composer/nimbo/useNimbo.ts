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
import { scrollerOf } from '@/lib/geometry';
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
  /** How far it may go from its seat: a drag past the pane's edge would make the page scroll. */
  within: { left: number; right: number; top: number; bottom: number };
}

/** The room around its `seat` in the pane that scrolls it, or else in the window. */
function roomAround(element: HTMLElement, seat: DOMRect): Press['within'] {
  const pane =
    scrollerOf(element)?.getBoundingClientRect() ??
    new DOMRect(0, 0, window.innerWidth, window.innerHeight);
  return {
    left: pane.left - seat.left,
    right: pane.right - seat.right,
    top: pane.top - seat.top,
    bottom: pane.bottom - seat.bottom,
  };
}

const clamp = (value: number, least: number, most: number) =>
  Math.max(least, Math.min(most, value));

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

/** What Nimbo does: it looks about, sleeps, and answers a poke, a stroke and being picked up. */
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
  const press = useRef<Press | null>(null);
  /** Its way back to its seat. */
  const drift = useRef<Animation | null>(null);
  /** Set as it is let go, whose click is not a poke. */
  const dropped = useRef(false);
  const stroke = useRef({ x: 0, way: 0, turns: 0, last: 0 });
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
  useEffect(() => {
    cheers.current = cheering;
    if (!cheering) return undefined;
    // In the reader's hand it cheers once it is let go.
    if (!press.current?.held) {
      feel('cheering');
      if (figure.current) playTrick(figure.current, 0);
    }
    return () => {
      if (!press.current?.held) feel(rest);
    };
  }, [cheering, feel, rest]);

  // Where it looks is written to the element: a moving pointer must not draw the page again.
  useEffect(() => {
    let frame = 0;
    let sleep = 0;
    let readsUntil = 0;
    const look = (x: number, y: number) => {
      button.current?.style.setProperty('--ui-nimbo-look', at(x * LOOK, y * LOOK));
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

  /** A cheer lasts until the task has started, and nothing cuts the rain short. */
  const minds = () => !cheers.current && Date.now() >= pokes.current.rainsUntil;

  const poke = () => {
    if (!minds()) return;
    onPlay?.('poke');
    const now = Date.now();
    const count = now - pokes.current.last < POKE_GAP_MS ? pokes.current.count + 1 : 1;
    pokes.current = { count, last: now, rainsUntil: 0 };
    if (count >= POKES_TO_RAIN) {
      pokes.current = { count: 0, last: 0, rainsUntil: now + RAIN_MS };
      const rainbow = () => feel('rainbow', RAIN_MS);
      if (rest === 'stormy') rainbow();
      else feel('stormy', RAIN_MS, rainbow);
      return;
    }
    feel('happy', MOOD_MS);
    if (figure.current) playTrick(figure.current, count - 1);
  };

  function onPointerDown(event: ReactPointerEvent<HTMLButtonElement>) {
    // A second finger does not take it from the first.
    if (event.button !== 0 || press.current) return;
    dropped.current = false;
    const element = event.currentTarget;
    // Caught on its way back, it stays where it was caught. The movement goes first: it would
    // hide the drag.
    const caught = element.getBoundingClientRect();
    drift.current?.cancel();
    drift.current = null;
    const seat = element.getBoundingClientRect();
    const [x, y] = [caught.left - seat.left, caught.top - seat.top];
    press.current = {
      id: event.pointerId,
      x: event.clientX - x,
      y: event.clientY - y,
      held: Math.hypot(x, y) >= 1,
      within: roomAround(element, seat),
    };
    if (press.current.held) {
      element.style.transform = at(x, y);
      feel('held');
    }
    element.setPointerCapture?.(event.pointerId);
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
    if (minds()) feel('happy', MOOD_MS);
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
    if (!now.held) {
      now.held = true;
      onPlay?.('held');
      pokes.current.rainsUntil = 0;
      feel('held');
    }
    const { left, right, top, bottom } = now.within;
    event.currentTarget.style.transform = at(clamp(x, left, right), clamp(y, top, bottom));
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
    // The release may end in a click, which is not a poke.
    dropped.current = event.type === 'pointerup';
    if (cheers.current) feel('cheering');
    else feel('happy', MOOD_MS);
    if (motionAllowed(element)) {
      drift.current = element.animate([{ transform: from }, { transform: 'none' }], {
        duration: UI_DURATION_GENTLE_MS,
        easing: UI_SPRING_SNAPPY,
      });
    }
  }

  function onClick(event: ReactMouseEvent) {
    // A key's click, whose `detail` is 0, never ends a drag.
    const afterDrop = dropped.current && event.detail !== 0;
    dropped.current = false;
    if (!afterDrop) poke();
  }

  return {
    button,
    figure,
    mood: mood === rest && feels ? feels : mood,
    handlers: {
      onClick,
      // The caret stays in the prompt, and a phone's keyboard stays open.
      onMouseDown: (event: ReactMouseEvent) => event.preventDefault(),
      onPointerDown,
      onPointerMove,
      onPointerUp: letGo,
      onPointerCancel: letGo,
      onLostPointerCapture: letGo,
    },
  };
}
