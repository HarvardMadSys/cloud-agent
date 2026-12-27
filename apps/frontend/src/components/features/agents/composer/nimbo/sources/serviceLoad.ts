'use client';

import { useEffect, useRef, useState } from 'react';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { SERVICE_LOAD_KEY, useServiceLoad, type ServiceLoad } from '../useServiceLoad';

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

/** Whether the service itself said that its load is normal, in its last answer. */
function answeredNormal(): boolean {
  return (
    appQueryClient.getQueryData(SERVICE_LOAD_KEY) === 'normal' &&
    appQueryClient.getQueryState(SERVICE_LOAD_KEY)?.status !== 'error'
  );
}

function fullNow(): NimboReaction {
  if (!fullLine.normalSince || Date.now() - fullLine.saidAt < FULL_SAID_EVERY_MS)
    return FULL_UNSAID;
  // A new object is a new happening, which may say its line again. The time counts from when it
  // is said: one that was made and never shown, as on a page that was left, keeps nothing back.
  return {
    ...FULL,
    onSaid: () => {
      fullLine.saidAt = Date.now();
      fullLine.normalSince = false;
    },
  };
}

/**
 * Nimbo is the service, and shows how loaded it is: busy while a task may start slower, behind a
 * stack of papers while a new one has to wait, and glad for a moment when that has passed.
 */
export function useLoadShown(signedIn = true): NimboReaction | null {
  const level = useServiceLoad(signedIn);
  const [held, setHeld] = useState<NimboReaction | null>(null);
  const [relief, fire] = useNimboMoment();
  const before = useRef<ServiceLoad | null>(null);
  useEffect(() => {
    const was = before.current;
    // Once for each level: a development build runs an effect twice.
    if (was === level) return;
    before.current = level;
    if (level === 'full') setHeld(fullNow());
    else setHeld(level === 'busy' ? BUSY : null);
    // The hook says `normal` too before its first answer and after a read that failed.
    if (level !== 'normal' || !answeredNormal()) return;
    fullLine.normalSince = true;
    if (was === 'busy' || was === 'full') fire(RELIEVED);
  }, [level, fire]);
  // The relief of an earlier time does not show over a load that is back.
  return held ?? (level === 'normal' ? relief : null);
}
