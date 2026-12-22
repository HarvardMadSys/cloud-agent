'use client';

import { useLayoutEffect, useRef, type RefObject } from 'react';
import { inertCopy } from '@/lib/exitGhost';
import { slideFrom } from '@/lib/glide';
import {
  fadeAllowed,
  motionAllowed,
  UI_DURATION_ENTER_MS,
  UI_DURATION_EXIT_MS,
  UI_DURATION_FAST_MS,
  UI_EASE,
  UI_SHIFT_SM_PX,
} from '@/lib/motion';

/** How far below its place the tray starts and ends: it comes from the composer. */
const TRAVEL_PX = 2 * UI_SHIFT_SM_PX;

function enter(tray: HTMLElement) {
  if (!fadeAllowed(tray)) return;
  const moves = motionAllowed(tray);
  tray.animate([{ opacity: 0 }, { opacity: 1 }], {
    duration: moves ? UI_DURATION_ENTER_MS : UI_DURATION_FAST_MS,
    easing: UI_EASE,
  });
  if (moves) slideFrom(tray, TRAVEL_PX);
}

/**
 * Draws the tray leaving, as an inert copy where it stood. The tray is part
 * of the page's flow, so the copy is fixed over the page and holds no room.
 */
function leave(tray: HTMLElement, read: RefObject<boolean>) {
  const host = tray.parentElement;
  if (!host || !fadeAllowed(tray)) return;
  const { top, left, width, height } = tray.getBoundingClientRect();
  if (!width || !height) return;
  const { opacity } = getComputedStyle(tray);
  const copy = inertCopy(tray);
  Object.assign(copy.style, {
    position: 'fixed',
    top: `${top}px`,
    left: `${left}px`,
    width: `${width}px`,
    height: `${height}px`,
    margin: '0',
  });
  queueMicrotask(() => {
    if (tray.isConnected || !host.isConnected || !read.current) return;
    host.append(copy);
    // Something above it can be what it is placed against, not the window.
    const at = copy.getBoundingClientRect();
    copy.style.top = `${top - (at.top - top)}px`;
    copy.style.left = `${left - (at.left - left)}px`;
    const moves = motionAllowed(copy);
    const to = moves ? { opacity: 0, transform: `translateY(${TRAVEL_PX}px)` } : { opacity: 0 };
    const from = moves ? { opacity, transform: 'translateY(0)' } : { opacity };
    const remove = () => copy.remove();
    copy
      .animate([from, to], {
        duration: moves ? UI_DURATION_EXIT_MS : UI_DURATION_FAST_MS,
        easing: UI_EASE,
        fill: 'forwards',
      })
      .finished.then(remove, remove);
  });
}

/**
 * Inside the tray's root: the tray rises from the composer as it appears and
 * sinks back as it goes, while the page watches a queue it has `read`. One
 * that is there when the page opens, or that goes because another
 * conversation has the page, is simply there, or gone.
 */
export function QueueTrayMotion({ read }: { read: RefObject<boolean> }) {
  const mark = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const tray = mark.current?.parentElement;
    if (!tray) return undefined;
    if (read.current) enter(tray);
    return () => leave(tray, read);
  }, [read]);
  return <span ref={mark} hidden />;
}
