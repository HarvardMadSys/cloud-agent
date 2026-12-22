'use client';

import { useLayoutEffect, useReducer, useRef, useState } from 'react';
import { motionAllowed, UI_DURATION_ENTER_MS, UI_DURATION_EXIT_MS, UI_EASE } from '@/lib/motion';

function durationOf(from: number, to: number): number {
  return to > from ? UI_DURATION_ENTER_MS : UI_DURATION_EXIT_MS;
}

/**
 * The attachment strip's height, animated as its contents change, so that the message box under it
 * does not jump. Only the space is animated: a removed attachment unmounts at once, and no add,
 * remove or send waits for the motion.
 *
 * `count` is how many items the strip shows. `shape` is replaced whenever what it draws may have
 * changed height without a change in count: the motion then starts in that commit, before the
 * browser lays the contents out, instead of a frame later through the ResizeObserver.
 */
export function useCollapseHeight(count: number, shape: unknown = 0) {
  const frameRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const [mounted, setMounted] = useState(count > 0);
  /** Bumped per motion, so that a superseded one cannot settle over its successor. */
  const generation = useRef(0);
  const running = useRef<Animation | null>(null);
  /** Set when the strip is appearing; there the only honest start is zero. */
  const growFromZero = useRef(false);
  /** The visual height an interrupted motion was cut at, before it snapped. */
  const interruptedAt = useRef<number | null>(null);
  /**
   * The height the frame rests at once its motion is over. Remembered, since by the time the effect
   * runs an unstyled frame already measures the new contents. Null until first measured, so that a
   * strip mounting with contents does not animate in.
   */
  const resting = useRef<number | null>(null);
  /** Set from when an emptied strip has closed until it is unmounted or filled again. */
  const closing = useRef(false);
  const counted = useRef(count);
  counted.current = count;
  /** Bumped when the contents resized on their own, to run the motion again. */
  const [resized, remeasure] = useReducer((n: number) => n + 1, 0);
  /** The `resized` the last measurement was made for. */
  const measuredFor = useRef(resized);

  // The contents can also change height on their own, as when a row rewraps: run the motion again
  // from wherever it is.
  useLayoutEffect(() => {
    const content = contentRef.current;
    if (!mounted || !content || typeof ResizeObserver !== 'function') return;
    const observer = new ResizeObserver(() => {
      const needed = counted.current > 0 ? content.offsetHeight : 0;
      if (needed !== resting.current) remeasure();
    });
    observer.observe(content);
    return () => observer.disconnect();
  }, [mounted]);

  useLayoutEffect(() => {
    if (!mounted) {
      closing.current = false;
      // The contents must exist to be measured: mount them, and grow from nothing in the next
      // effect.
      if (count > 0) {
        growFromZero.current = true;
        setMounted(true);
      }
      return;
    }
    const frame = frameRef.current;
    const content = contentRef.current;
    if (!frame || !content) return;
    if (closing.current) {
      // Something was attached after the strip closed but before it was unmounted: keep it mounted.
      closing.current = false;
      setMounted(true);
    }

    // The ResizeObserver asks once the browser has drawn the new contents. With no motion to
    // follow, holding the old height would lay the composer out at a height it no longer has.
    const observed = measuredFor.current !== resized;
    measuredFor.current = resized;
    const moving = motionAllowed(frame);

    const from = growFromZero.current
      ? 0
      : (interruptedAt.current ?? resting.current ?? frame.getBoundingClientRect().height);
    // A motion cut short left the frame at its target, not where it was drawn, so it is always
    // held.
    const cut = interruptedAt.current !== null;
    growFromZero.current = false;
    interruptedAt.current = null;
    // Hold the box while the contents are measured. That read lays the page out, and a composer
    // that is shorter for one layout makes the browser clamp a transcript's scroll offset, which
    // the conversation takes for the reader leaving the end.
    if (moving || !observed || cut) {
      frame.style.overflow = 'hidden';
      frame.style.height = `${from}px`;
    }
    const target = count > 0 ? content.offsetHeight : 0;
    resting.current = target;

    const current = ++generation.current;
    running.current?.cancel();
    running.current = null;

    const settle = () => {
      if (generation.current !== current) return;
      frame.style.willChange = '';
      // An emptied strip stays held at nothing until it is unmounted: released first, its padding
      // would show for a frame and a transcript at its end would stop following.
      if (count === 0) {
        frame.style.height = '0px';
        frame.style.overflow = 'hidden';
        closing.current = true;
        setMounted(false);
        return;
      }
      frame.style.height = '';
      frame.style.overflow = '';
    };

    if (!moving || from === target) {
      settle();
      return;
    }

    frame.style.height = `${target}px`;
    frame.style.willChange = 'height';
    const animation = frame.animate([{ height: `${from}px` }, { height: `${target}px` }], {
      duration: durationOf(from, target),
      easing: UI_EASE,
    });
    running.current = animation;
    animation.onfinish = () => {
      if (running.current === animation) running.current = null;
      settle();
    };
    return () => {
      // Remember where the motion was cut: `cancel` snaps to its target.
      if (running.current !== animation) return;
      running.current = null;
      interruptedAt.current = frame.getBoundingClientRect().height;
      animation.cancel();
    };
  }, [count, mounted, resized, shape]);

  return { frameRef, contentRef, mounted };
}
