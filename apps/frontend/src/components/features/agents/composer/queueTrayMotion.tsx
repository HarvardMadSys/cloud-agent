'use client';

import { useLayoutEffect, useRef, type RefObject } from 'react';
import { correctPlace, exitCopy, inertCopy, placeCopy } from '@/lib/exitGhost';
import { playFadeIn } from '@/lib/fade';
import { slideFrom } from '@/lib/glide';
import { fadeAllowed, motionAllowed, UI_SHIFT_SM_PX } from '@/lib/motion';

/** How far below its place the tray starts and ends: it comes from the composer. */
const TRAVEL_PX = 2 * UI_SHIFT_SM_PX;

function enter(tray: HTMLElement) {
  if (!fadeAllowed(tray)) return;
  playFadeIn(tray);
  if (motionAllowed(tray)) slideFrom(tray, TRAVEL_PX);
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
  placeCopy(copy, 'fixed', { top, left, width, height });
  queueMicrotask(() => {
    if (tray.isConnected || !host.isConnected || !read.current) return;
    host.append(copy);
    correctPlace(copy, { top, left });
    const sunk = { opacity: 0, transform: `translateY(${TRAVEL_PX}px)` };
    if (motionAllowed(copy)) exitCopy(copy, { opacity, transform: 'translateY(0)' }, sunk);
    else exitCopy(copy, { opacity });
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
