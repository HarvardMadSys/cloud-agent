'use client';

import { useLayoutEffect, useReducer, useRef, useState, type RefObject } from 'react';

/**
 * Make room for the attachment strip, and give it back, without a jump.
 *
 * The composer is a column: anything the strip gains or loses — a first
 * picture arriving, the last one being removed, one more thumbnail pushing the
 * row onto a second line — moves the message box and everything under it.
 * Animating that one box's height keeps the change continuous instead of
 * snapping.
 *
 * Only the container's height is animated. Its contents stay React's: a removed
 * attachment is unmounted at once, so nothing here holds a stale entry or a
 * revoked preview URL. The motion decides how tall the space is drawn for the
 * next few frames; it never delays a real add, remove or send.
 */

/** Long enough to read as motion, short enough not to lag behind a fast user. */
const DURATION_MS = 180;

/** The compositor's easing, as used by the rest of the card entrances. */
const EASING = 'cubic-bezier(0.2, 0, 0, 1)';

/**
 * Whether motion is wanted, and the frame can run it.
 *
 * `prefers-reduced-motion` is honoured here as well as in the stylesheet: the
 * stylesheet's blanket `transition: none` cannot switch off a Web Animation, so
 * an explicit check is what makes the reduced-motion case land immediately.
 */
function motionAllowed(frame: HTMLElement): boolean {
  if (typeof frame.animate !== 'function') return false;
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  try {
    return !window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  } catch {
    // A media query that cannot answer is no reason to make the UI jump.
    return false;
  }
}

interface CollapseHeight {
  /** The box whose height is animated. */
  frameRef: RefObject<HTMLDivElement>;
  /** The contents; their natural height is the target. */
  contentRef: RefObject<HTMLDivElement>;
  /** True while the strip has contents, or is still closing from having had some. */
  mounted: boolean;
}

/**
 * @param count how many items the strip is currently showing.
 * @param shape a value the caller replaces, compared by identity, whenever what
 *   it draws may have changed without a change in count: a picture that becomes
 *   a chip, an upload that lands or is refused. The motion then starts in that
 *   commit, before the browser lays the new contents out, instead of a frame
 *   later through the ResizeObserver. A replacement that changes no height
 *   costs one measurement; a running motion restarts from where it is drawn.
 */
export function useCollapseHeight(count: number, shape: unknown = 0): CollapseHeight {
  const frameRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const [mounted, setMounted] = useState(count > 0);
  /** Bumped per motion so a superseded one cannot settle over its successor. */
  const generation = useRef(0);
  const running = useRef<Animation | null>(null);
  /** Set when the strip is appearing; there the only honest start is zero. */
  const growFromZero = useRef(false);
  /** The visual height an interrupted motion was cut at, before it snapped. */
  const interruptedAt = useRef<number | null>(null);
  /**
   * The height the frame rests at once its motion is over. It has to be
   * remembered: this effect runs once the new contents are in the document, and
   * an unstyled frame already measures *their* height by then, so measuring it
   * here would make every change look like no change at all. Unknown (null)
   * until the first measurement, so a strip that mounts with contents does not
   * animate in from nothing.
   */
  const resting = useRef<number | null>(null);
  /**
   * Set once an emptied strip has finished closing and asked to be unmounted,
   * until it is unmounted, or filled again before that.
   */
  const closing = useRef(false);
  const counted = useRef(count);
  counted.current = count;
  /** Bumped when the contents resized on their own, to run the motion again. */
  const [resized, remeasure] = useReducer((n: number) => n + 1, 0);
  /** The `resized` the last measurement was made for. */
  const measuredFor = useRef(resized);

  // The contents can change height without a change in count: a picture that
  // cannot be decoded becomes a chip, an upload lands or is refused and its
  // chip says something else, a row rewraps when the window is resized. That
  // can happen in the middle of a motion, too. Whenever what the contents need
  // differs from where the frame is resting or heading, run the motion again
  // from where it is. Changes the caller reports through `shape` have started
  // their motion by the time this sees them; the rest start here, a frame after
  // they are drawn.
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
      // Appearing: the contents have to exist before they can be measured, so
      // mount them first and let the next layout effect grow from nothing.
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
      // Something was attached after the strip closed but before it was
      // unmounted. Take the unmount back rather than tear the strip down and
      // build it again: it is still held at nothing, and grows from there.
      closing.current = false;
      setMounted(true);
    }

    // A remeasure the ResizeObserver asked for comes once the browser has drawn
    // the new contents. With no motion to follow, holding the old height for the
    // read would lay the composer out at a height it no longer has.
    const observed = measuredFor.current !== resized;
    measuredFor.current = resized;
    const moving = motionAllowed(frame);

    // Start where the box is drawn: at zero when appearing, at the height an
    // interrupted motion had reached, or at the height it was resting at.
    const from = growFromZero.current
      ? 0
      : (interruptedAt.current ?? resting.current ?? frame.getBoundingClientRect().height);
    // A motion cut short has left the frame at the target it was heading for,
    // not where it was drawn, so it is held even when no motion follows.
    const cut = interruptedAt.current !== null;
    growFromZero.current = false;
    interruptedAt.current = null;
    // Hold the box there while the contents are measured. Reading them lays
    // the page out, and an unstyled frame would already take their new height
    // in that layout, although the motion starts from the old one. A composer
    // that is shorter for that one layout is enough for the browser to clamp
    // the scroll offset of a transcript at its end, and the conversation takes
    // the jump for the reader leaving the end and stops following.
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
      // Only an emptied strip goes away; a motion whose delta is zero (an
      // unmeasurable layout, say) leaves what is drawn alone. An emptied strip
      // stays held at nothing until it is gone: letting go first would draw
      // its contents' padding for the frame before React unmounts it, so the
      // composer would grow and shrink again, and a transcript at its end
      // would stop following.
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

    // Nothing to animate — no layout engine, reduced motion, or no change at
    // all: land on the final state at once.
    if (!moving || from === target) {
      settle();
      return;
    }

    frame.style.height = `${target}px`;
    frame.style.willChange = 'height';
    const animation = frame.animate([{ height: `${from}px` }, { height: `${target}px` }], {
      duration: DURATION_MS,
      easing: EASING,
    });
    running.current = animation;
    animation.onfinish = () => {
      if (running.current === animation) running.current = null;
      settle();
    };
    return () => {
      // A new target supersedes this one. Remember where the motion was cut so
      // the next one starts there rather than at the height `cancel` snaps to.
      if (running.current !== animation) return;
      running.current = null;
      interruptedAt.current = frame.getBoundingClientRect().height;
      animation.cancel();
    };
  }, [count, mounted, resized, shape]);

  return { frameRef, contentRef, mounted };
}
