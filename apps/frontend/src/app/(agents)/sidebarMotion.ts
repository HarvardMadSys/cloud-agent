'use client';

import { useCallback, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { motionAllowed, UI_DURATION_ENTER_MS, UI_DURATION_EXIT_MS, UI_EASE } from '@/lib/motion';

// The task list's width moves when the reader opens or closes it, or a run
// folds it for them, so the page beside it widens or narrows in view instead
// of jumping. Only the frame around the list is animated. The list itself
// stays React's: a closing list is kept drawn, and inert, until the frame has
// shrunk to nothing, and is then unmounted as a closed list always was.

/**
 * An opening list arrives, at the pace of the page's entrances; a closing one
 * leaves, about 30% faster.
 */
export const SIDEBAR_MOTION_MS: Record<Direction, number> = {
  open: UI_DURATION_ENTER_MS,
  close: UI_DURATION_EXIT_MS,
};

export type Direction = 'open' | 'close';

interface SidebarMotion {
  /** The frame around the list, whose width is animated. */
  frameRef: RefObject<HTMLDivElement>;
  /** The list is closed but still shrinking: keep drawing it. */
  closing: boolean;
  /** A motion is under way, for whatever moves in step with it. */
  moving: boolean;
  /** Which way it goes, so what moves in step takes its duration. */
  direction: Direction | null;
  /** Animate the change the caller makes to the list in the same event. */
  start: (direction: Direction) => void;
}

/**
 * @param collapsed whether the list is closed, as the reader now sees it.
 * @param enabled false where the list is not beside the page (a phone).
 */
export function useSidebarMotion(collapsed: boolean, enabled: boolean): SidebarMotion {
  const frameRef = useRef<HTMLDivElement>(null);
  const [motion, setMotion] = useState<{ direction: Direction } | null>(null);
  /** The width a motion was cut short at, where the next one starts. */
  const interruptedAt = useRef<number | null>(null);
  /**
   * The list as last drawn. `start` reads it from here so that it keeps one
   * identity: the layout builds the fold it hands every page on `start`, and
   * a new one each time the list opened or closed re-rendered the page.
   */
  const drawnList = useRef({ collapsed, enabled });
  useLayoutEffect(() => {
    drawnList.current = { collapsed, enabled };
  }, [collapsed, enabled]);

  const start = useCallback((direction: Direction) => {
    // `collapsed` is already where a running motion is headed, so a
    // request to go there again changes nothing.
    if ((direction === 'close') === drawnList.current.collapsed) return;
    const frame = frameRef.current;
    if (drawnList.current.enabled && frame && motionAllowed(frame)) setMotion({ direction });
  }, []);

  useLayoutEffect(() => {
    const frame = frameRef.current;
    if (!motion) return;
    // Only the change it was started for moves. Anything else, such as the
    // window becoming a phone's, lands at once.
    if (!frame || !enabled || (motion.direction === 'close') !== collapsed) {
      interruptedAt.current = null;
      setMotion(null);
      return;
    }
    const natural = frame.getBoundingClientRect().width;
    const from = interruptedAt.current ?? (motion.direction === 'open' ? 0 : natural);
    const to = motion.direction === 'open' ? natural : 0;
    interruptedAt.current = null;
    if (from === to) {
      setMotion(null);
      return;
    }
    frame.style.overflow = 'hidden';
    if (motion.direction === 'close') frame.setAttribute('inert', '');
    // Held at the end until React has drawn the result: a closed list is
    // unmounted then, in the same commit that lets go of the frame.
    const animation = frame.animate([{ width: `${from}px` }, { width: `${to}px` }], {
      duration: SIDEBAR_MOTION_MS[motion.direction],
      easing: UI_EASE,
      fill: 'forwards',
    });
    let finished = false;
    animation.onfinish = () => {
      finished = true;
      setMotion((current) => (current === motion ? null : current));
    };
    return () => {
      // A new motion starts where this one is drawn, not where `cancel` snaps.
      if (!finished) interruptedAt.current = frame.getBoundingClientRect().width;
      animation.cancel();
      frame.style.overflow = '';
      frame.removeAttribute('inert');
    };
  }, [motion, collapsed, enabled]);

  return {
    frameRef,
    closing: collapsed && motion?.direction === 'close',
    moving: motion !== null,
    direction: motion?.direction ?? null,
    start,
  };
}
