'use client';

import { useEffect, useState } from 'react';
import { isReconnecting } from '@/lib/api/serverReach';
import { BAND, type NimboReaction } from '../reactions';

/** A connection lost for less than this does not show. */
export const OFFLINE_AFTER_MS = 2_000;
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

let saidAt = -Infinity;

/** For a test: as if the page had just been loaded. */
export function forgetOfflineLine() {
  saidAt = -Infinity;
}

/**
 * Nimbo is sad while the browser has no connection, and glad when it is back. It says so unless
 * the page's own notice (`ReconnectingNotice`) is up by then, and not over and over on a
 * connection that comes and goes.
 */
export function useOfflineShown(): NimboReaction | null {
  const [lost, setLost] = useState<NimboReaction | null>(null);
  const [found, setFound] = useState<NimboReaction | null>(null);
  useEffect(() => {
    let timer: number | undefined;
    let forget: number | undefined;
    let shown: NimboReaction | null = null;
    const show = () => {
      timer = undefined;
      const says = !isReconnecting() && Date.now() - saidAt >= OFFLINE_SAID_EVERY_MS;
      if (says) saidAt = Date.now();
      shown = says ? { ...LOST, says: 'nimbo.offline', informs: true, repeats: true } : LOST;
      setLost(shown);
    };
    const offline = () => {
      // Its word that the connection is back may still wait, and is no longer true.
      window.clearTimeout(forget);
      setFound(null);
      if (!shown) timer ??= window.setTimeout(show, OFFLINE_AFTER_MS);
    };
    const online = () => {
      window.clearTimeout(timer);
      timer = undefined;
      if (!shown) return;
      const says = shown.says !== undefined;
      shown = null;
      setLost(null);
      setFound(
        says ? { ...FOUND, says: 'nimbo.online', informs: true, repeats: true } : { ...FOUND },
      );
      window.clearTimeout(forget);
      forget = window.setTimeout(() => setFound(null), says ? ONLINE_WAITS_MS : FOUND.moodMs);
    };
    if (navigator.onLine === false) offline();
    window.addEventListener('offline', offline);
    window.addEventListener('online', online);
    return () => {
      window.clearTimeout(timer);
      window.clearTimeout(forget);
      window.removeEventListener('offline', offline);
      window.removeEventListener('online', online);
    };
  }, []);
  return lost ?? found;
}
