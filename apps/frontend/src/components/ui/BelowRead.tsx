'use client';

import { useEffect, useRef, useState, type ReactNode, type RefObject } from 'react';

/** How long what is below waits for a slow answer above it. */
export const ABOVE_WAIT_MS = 3000;

/**
 * Whether to draw something whose place depends on a read above it: once that is `ready` (answered
 * or failed), so that it is drawn where it stays, but after `ABOVE_WAIT_MS` at most, so that a read
 * that hangs does not hide what the others answered. Once drawn, it stays drawn.
 */
export function useDrawn(ready: boolean): boolean {
  const [drawn, setDrawn] = useState(ready);
  if (ready && !drawn) setDrawn(true);
  useEffect(() => {
    if (drawn) return undefined;
    const timer = window.setTimeout(() => setDrawn(true), ABOVE_WAIT_MS);
    return () => window.clearTimeout(timer);
  }, [drawn]);
  return ready || drawn;
}

/**
 * What is laid out below a list still being read, whose length nobody knows yet. It is mounted at
 * once, so its own reads start with the list's, and drawn as `useDrawn` says: the answer does not
 * push it down.
 */
export function BelowRead({ ready, children }: { ready: boolean; children: ReactNode }) {
  const drawn = useDrawn(ready);
  const below = useRef<HTMLDivElement>(null);
  useLanding(below, drawn, ready);
  return (
    <div ref={below} hidden={!drawn}>
      {children}
    </div>
  );
}

/**
 * What is drawn already and may still be pushed down by a read above it, until that is `ready`:
 * what the address names in it is brought into view again then.
 */
export function LandsAgain({ ready, children }: { ready: boolean; children: ReactNode }) {
  const below = useRef<HTMLDivElement>(null);
  useLanding(below, true, ready);
  return <div ref={below}>{children}</div>;
}

/**
 * Brings what the address names in `below` into view once it is `drawn`: the router and the browser
 * look once, on arrival, when it has no size. Again when what is above it is `ready`, which may
 * have pushed it down. Not once the reader has scrolled or moved the focus.
 */
function useLanding(below: RefObject<HTMLElement>, drawn: boolean, ready: boolean) {
  const left = useRef(false);
  /** How far the page is scrolled when nobody has scrolled it since. */
  const rest = useRef(0);

  useEffect(() => {
    const main = below.current?.closest('main');
    if (!main) return undefined;
    const arrivedWith = document.activeElement;
    rest.current = main.scrollTop;
    const onScroll = () => {
      if (main.scrollTop !== rest.current) left.current = true;
    };
    // A window that is returned to tells of the focus it had again.
    const onFocus = ({ target }: FocusEvent) => {
      if (target !== arrivedWith) left.current = true;
    };
    main.addEventListener('scroll', onScroll, { passive: true });
    document.addEventListener('focusin', onFocus);
    return () => {
      main.removeEventListener('scroll', onScroll);
      document.removeEventListener('focusin', onFocus);
    };
  }, [below]);

  useEffect(() => {
    const named = document.getElementById(window.location.hash.slice(1));
    if (!drawn || left.current || !named || !below.current?.contains(named)) return;
    named.scrollIntoView();
    rest.current = named.closest('main')?.scrollTop ?? 0;
  }, [below, drawn, ready]);
}
