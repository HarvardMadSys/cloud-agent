'use client';

import { useCallback, useLayoutEffect, useMemo, useRef, useState, type RefObject } from 'react';
import type { ListMotion } from '@/components/features/agents/sidebar/sidebarMotionSignal';
import { motionAllowed, UI_DURATION_ENTER_MS, UI_DURATION_EXIT_MS, UI_EASE } from '@/lib/motion';

// Only the frame around the task list is animated. A closing list is kept drawn, and inert, until
// the frame has shrunk to nothing.

/** A closing list leaves about 30% faster than an opening one arrives. */
const SIDEBAR_MOTION_MS: Record<Direction, number> = {
  open: UI_DURATION_ENTER_MS,
  close: UI_DURATION_EXIT_MS,
};

export type Direction = 'open' | 'close';

interface SidebarMotion {
  frameRef: RefObject<HTMLDivElement>;
  railRef: RefObject<HTMLDivElement>;
  /** The list is closed but still shrinking: keep drawing it. */
  closing: boolean;
  direction: Direction | null;
  /** Animate the change the caller makes to the list in the same event. */
  start: (direction: Direction) => void;
  signal: ListMotion;
}

/** @param enabled false where the list is not beside the page (a phone). */
export function useSidebarMotion(collapsed: boolean, enabled: boolean): SidebarMotion {
  const frameRef = useRef<HTMLDivElement>(null);
  const railRef = useRef<HTMLDivElement>(null);
  const [motion, setMotion] = useState<{ direction: Direction } | null>(null);
  /** The width a motion was cut short at, where the next one starts. */
  const interruptedAt = useRef<number | null>(null);
  /** The frame's width when the running animation ends; null when none runs. */
  const target = useRef<number | null>(null);
  /**
   * The list as last drawn, in a ref so that `start` keeps one identity and pages do not
   * re-render.
   */
  const drawnList = useRef({ collapsed, enabled });
  useLayoutEffect(() => {
    drawnList.current = { collapsed, enabled };
  }, [collapsed, enabled]);

  const start = useCallback((direction: Direction) => {
    // The running motion is already headed there.
    if ((direction === 'close') === drawnList.current.collapsed) return;
    const frame = frameRef.current;
    if (drawnList.current.enabled && frame && motionAllowed(frame)) setMotion({ direction });
  }, []);

  useLayoutEffect(() => {
    const frame = frameRef.current;
    if (!motion) return;
    // Anything but the change it was started for, such as the window becoming a phone's, lands at
    // once.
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
    // Held at the end until React has unmounted a closed list, in the commit that lets go of the
    // frame.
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

  // The page widens by as much as the frame narrows, less what the rail's place grows.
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
    direction: motion?.direction ?? null,
    start,
    signal,
  };
}
