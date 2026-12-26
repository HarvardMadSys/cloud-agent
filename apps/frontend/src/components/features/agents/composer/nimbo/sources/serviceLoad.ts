'use client';

import { useEffect, useRef, useState } from 'react';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';
import { useServiceLoad, type ServiceLoad } from '../useServiceLoad';

/** It says again that it is full at most this often. */
export const FULL_SAID_EVERY_MS = 10 * 60_000;

const BUSY: NimboReaction = {
  id: 'load.busy',
  mood: 'busy',
  says: 'nimbo.load.busy',
  informs: true,
  priority: BAND.SERVICE + 20,
};
const FULL: NimboReaction = {
  id: 'load.full',
  mood: 'busy',
  wears: 'papers',
  says: 'nimbo.load.full',
  informs: true,
  repeats: true,
  priority: BAND.SERVICE + 30,
};
/** Full again too soon after saying so, or without a normal time between: the look, no line. */
const FULL_UNSAID: NimboReaction = { ...FULL, says: undefined };
const RELIEVED: NimboReaction = {
  id: 'load.normal',
  mood: 'happy',
  moodMs: 1_800,
  priority: BAND.SERVICE + 20,
};

/** Since the page was loaded: when it last said it was full, and whether it was normal since. */
const fullLine = { saidAt: -Infinity, normalSince: true };

/** For a test: as if the page had just been loaded. */
export function forgetFullLine() {
  fullLine.saidAt = -Infinity;
  fullLine.normalSince = true;
}

function fullNow(): NimboReaction {
  const now = Date.now();
  if (!fullLine.normalSince || now - fullLine.saidAt < FULL_SAID_EVERY_MS) return FULL_UNSAID;
  fullLine.saidAt = now;
  fullLine.normalSince = false;
  // A new object is a new happening, which may say its line again.
  return { ...FULL };
}

/**
 * Nimbo is the service, and shows how loaded it is: busy while a task may start slower, behind a
 * stack of papers while a new one has to wait, and glad for a moment when that has passed.
 */
export function useLoadShown(signedIn = true): NimboReaction | null {
  const level = useServiceLoad(signedIn);
  const [held, setHeld] = useState<NimboReaction | null>(null);
  const [relief, fire] = useNimboMoment();
  const before = useRef<ServiceLoad>('normal');
  useEffect(() => {
    const was = before.current;
    before.current = level;
    if (level === 'full') setHeld(fullNow());
    else setHeld(level === 'busy' ? BUSY : null);
    if (level !== 'normal') return;
    fullLine.normalSince = true;
    // A level that cannot be read is also `normal`, and without a connection that is no relief.
    if (was !== 'normal' && navigator.onLine !== false) fire(RELIEVED);
  }, [level, fire]);
  // The relief of an earlier time does not show over a load that is back.
  return held ?? (level === 'normal' ? relief : null);
}
