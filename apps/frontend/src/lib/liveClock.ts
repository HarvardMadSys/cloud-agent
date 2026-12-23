'use client';

import { useSyncExternalStore } from 'react';

const listeners = new Set<() => void>();
let nowMs = 0;
let timer: ReturnType<typeof setInterval> | undefined;

function tick() {
  nowMs = performance.now();
  for (const listener of listeners) listener();
}

function visibilityChanged() {
  clearInterval(timer);
  timer = undefined;
  if (document.visibilityState === 'hidden') return;
  tick();
  timer = setInterval(tick, 1_000);
}

/**
 * Calls `listener` every second while the page is shown, and at once when it is shown again. There
 * is one timer for them all, so times that stand side by side change together.
 */
export function onTick(listener: () => void): () => void {
  listeners.add(listener);
  if (listeners.size === 1) {
    nowMs = performance.now();
    document.addEventListener('visibilitychange', visibilityChanged);
    if (document.visibilityState !== 'hidden') timer = setInterval(tick, 1_000);
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) {
      clearInterval(timer);
      timer = undefined;
      document.removeEventListener('visibilitychange', visibilityChanged);
    }
  };
}

/** React reads `nowMs` before it subscribes, and the first listener moves it. */
function subscribe(listener: () => void) {
  const stop = onTick(listener);
  listener();
  return stop;
}

/**
 * The clock stands still while nobody listens, so the first view to read it again brings it up to
 * date. The other reads of that render get the same time, as React asks.
 */
function read(): number {
  if (listeners.size === 0) {
    const now = performance.now();
    if (now - nowMs > 1_000) nowMs = now;
  }
  return nowMs;
}

const identity = (value: number) => value;

/**
 * What `select` makes of `performance.now()`, which no change of the computer's clock moves. React
 * updates only consumers whose selected value changed. For a time to compare with a date, see
 * `useNow`.
 */
export function useLiveClock(): number;
export function useLiveClock<T>(select: (now: number) => T): T;
export function useLiveClock(select: (now: number) => unknown = identity) {
  return useSyncExternalStore(
    subscribe,
    () => select(read()),
    () => select(0),
  );
}

/** Text that says how long, kept right by itself: `read` is asked again on every tick. */
export function LiveText({ read }: { read: () => string }) {
  return useLiveClock(read);
}
