'use client';

import { useCallback, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react';
import type { ListMotion } from '@/components/features/agents/sidebar/sidebarMotionSignal';
import { motionAllowed, UI_DURATION_ENTER_MS, UI_DURATION_EXIT_MS, UI_EASE } from '@/lib/motion';

// The task list's width moves when the reader opens or closes it, or a run
// folds it for them, so the page beside it widens or narrows in view instead
// of jumping. Only the frame around the list is animated. The list itself
// stays React's: a closing list is kept drawn, and inert, until the frame has
// shrunk to nothing, and is then unmounted as a closed list always was.
// The page beside the list learns where each motion ends from `signal`, which
// the layout hands it (`sidebarMotionSignal.ts`).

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
  /** The place of the rail a closed list leaves, which grows as the list closes. */
  railRef: RefObject<HTMLDivElement>;
  /** The list is closed but still shrinking: keep drawing it. */
  closing: boolean;
  /** A motion is under way, for whatever moves in step with it. */
  moving: boolean;
  /** Which way it goes, so what moves in step takes its duration. */
  direction: Direction | null;
  /** Animate the change the caller makes to the list in the same event. */
  start: (direction: Direction) => void;
  /** The motion as the page beside the list needs it (`SidebarMotionSignal`). */
  signal: ListMotion;
}

/**
 * @param collapsed whether the list is closed, as the reader now sees it.
 * @param enabled false where the list is not beside the page (a phone).
 */
export function useSidebarMotion(collapsed: boolean, enabled: boolean): SidebarMotion {
  const frameRef = useRef<HTMLDivElement>(null);
  const railRef = useRef<HTMLDivElement>(null);
  const [motion, setMotion] = useState<{ direction: Direction } | null>(null);
  /** The width a motion was cut short at, where the next one starts. */
  const interruptedAt = useRef<number | null>(null);
  /** The frame's width when the running animation ends; null when none runs. */
  const target = useRef<number | null>(null);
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
    target.current = to;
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
      target.current = null;
      animation.cancel();
      frame.style.overflow = '';
      frame.removeAttribute('inert');
    };
  }, [motion, collapsed, enabled]);

  // Neither the frame nor the rail's place shrinks, and the page beside them
  // takes the rest of the window (`layout.tsx`). So the page widens by as much
  // as the frame narrows, less what the rail's place grows: the rail's place
  // ends as wide as the rail drawn in it, or at nothing where none is.
  const pageGrowth = useCallback(() => {
    const frame = frameRef.current;
    if (target.current === null || !frame) return null;
    const rail = railRef.current;
    const railNow = rail?.getBoundingClientRect().width ?? 0;
    const railEnd = rail?.firstElementChild?.getBoundingClientRect().width ?? 0;
    return frame.getBoundingClientRect().width - target.current + railNow - railEnd;
  }, []);
  const moving = motion !== null;
  const signal = useMemo(() => ({ moving, pageGrowth }), [moving, pageGrowth]);

  return {
    frameRef,
    railRef,
    closing: collapsed && motion?.direction === 'close',
    moving,
    direction: motion?.direction ?? null,
    start,
    signal,
  };
}
