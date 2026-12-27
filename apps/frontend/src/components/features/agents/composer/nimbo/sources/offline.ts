'use client';

import { useEffect, useState } from 'react';
import { isReconnecting, QUIET_MS, readsUnanswered } from '@/lib/api/serverReach';
import { BAND, type NimboReaction } from '../reactions';

/** A connection lost for less than this does not show. */
export const OFFLINE_AFTER_MS = 2_000;
/**
 * It says so only this long after the connection went: the page's own notice
 * (`ReconnectingNotice`) comes `QUIET_MS` after the first read that got no answer, and the two
 * must not both speak.
 */
export const OFFLINE_SAID_AFTER_MS = QUIET_MS + 1_500;
/**
 * Its word that the connection is back waits this long for its turn: the line before it may still
 * be up.
 */
export const ONLINE_WAITS_MS = 12_000;
/** It says that the connection is lost at most this often. */
export const OFFLINE_SAID_EVERY_MS = 10 * 60_000;

const priority = BAND.SERVICE + 60;
const LOST: NimboReaction = { id: 'offline', mood: 'sad', priority };
const FOUND: NimboReaction = { id: 'online', mood: 'happy', moodMs: 1_800, priority };

/** When it last said that the connection is lost, since the page was loaded. */
let saidAt = -Infinity;

/** For a test: as if the page had just been loaded. */
export function forgetOfflineLine() {
  saidAt = -Infinity;
}

/**
 * Nimbo is sad while the browser has no connection, and glad when it is back. Its face changes
 * first. It says so later, unless the page's own notice is up or on its way by then, and not over
 * and over on a connection that comes and goes.
 */
export function useOfflineShown(): NimboReaction | null {
  const [lost, setLost] = useState<NimboReaction | null>(null);
  const [found, setFound] = useState<NimboReaction | null>(null);
  useEffect(() => {
    let shows: number | undefined;
    let speaks: number | undefined;
    let forget: number | undefined;
    let shown = false;
    /** It said that the connection is lost, so it also says that it is back. */
    let told = false;
    const show = () => {
      shows = undefined;
      shown = true;
      setLost(LOST);
    };
    const speak = () => {
      speaks = undefined;
      // The notice is up, or reads already go unanswered and it will be.
      if (isReconnecting() || readsUnanswered()) return;
      if (Date.now() - saidAt < OFFLINE_SAID_EVERY_MS) return;
      setLost({
        ...LOST,
        says: 'nimbo.offline',
        informs: true,
        repeats: true,
        // Counted from when it is said: a line that was made and never shown keeps nothing back.
        onSaid: () => {
          saidAt = Date.now();
          told = true;
        },
      });
    };
    const offline = () => {
      // Its word that the connection is back may still wait, and is no longer true.
      window.clearTimeout(forget);
      setFound(null);
      if (shown) return;
      shows ??= window.setTimeout(show, OFFLINE_AFTER_MS);
      speaks ??= window.setTimeout(speak, OFFLINE_SAID_AFTER_MS);
    };
    const online = () => {
      window.clearTimeout(shows);
      window.clearTimeout(speaks);
      shows = undefined;
      speaks = undefined;
      if (!shown) return;
      const says = told;
      shown = false;
      told = false;
      setLost(null);
      const stay = (ms: number | undefined) => {
        window.clearTimeout(forget);
        forget = window.setTimeout(() => setFound(null), ms);
      };
      const spoken: NimboReaction = {
        ...FOUND,
        says: 'nimbo.online',
        informs: true,
        repeats: true,
        // Said after a wait, it stays for its face, which comes with its line.
        onSaid: () => stay(FOUND.moodMs),
      };
      setFound(says ? spoken : { ...FOUND });
      stay(says ? ONLINE_WAITS_MS : FOUND.moodMs);
    };
    if (navigator.onLine === false) offline();
    window.addEventListener('offline', offline);
    window.addEventListener('online', online);
    return () => {
      window.clearTimeout(shows);
      window.clearTimeout(speaks);
      window.clearTimeout(forget);
      window.removeEventListener('offline', offline);
      window.removeEventListener('online', online);
    };
  }, []);
  return lost ?? found;
}
