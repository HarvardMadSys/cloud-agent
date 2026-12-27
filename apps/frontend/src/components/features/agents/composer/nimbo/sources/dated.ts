'use client';

import { useEffect, useRef, useState } from 'react';
import { MOMENT_WAITS_MS, type NimboReaction } from '../reactions';
import { noteSeen, recallSeen, type NimboSeen } from '../seen';

/**
 * Its line is offered this long after the page shows: a greeting, which waits for the task list,
 * goes first, and this line then makes way for it.
 */
export const DATED_LINE_AFTER_MS = 2_000;

/** Something Nimbo wears on a date, with the line it says once on that date. */
export interface Dated {
  /** Names the date: another key is another happening. */
  key: string;
  wear: NimboReaction;
  /** Its line, and how saying it is remembered. Absent: it only wears it. */
  line?: {
    says: () => NonNullable<NimboReaction['says']>;
    wasSaid: (seen: NimboSeen) => boolean;
    said: (seen: NimboSeen) => NimboSeen;
  };
}

/**
 * What Nimbo wears while `dated` holds, as one state. Its line is offered while it has not been
 * said to `account` on that date and the tab is in view, and is remembered when it is said, not
 * before: a reader who leaves first hears it the next time. So does one to whom it had something
 * else to say first: a line that has waited `MOMENT_WAITS_MS` is not said on this visit, so that
 * it does not follow a greeting with a second one.
 */
export function useDated(account: string | undefined, dated: Dated | null): NimboReaction | null {
  const [worn, setWorn] = useState<NimboReaction | null>(null);
  const [shown, setShown] = useState(() => !document.hidden);
  useEffect(() => {
    const turned = () => setShown(!document.hidden);
    turned();
    document.addEventListener('visibilitychange', turned);
    return () => document.removeEventListener('visibilitychange', turned);
  }, []);
  const made = useRef<{ key: string; quiet: NimboReaction; speaks: NimboReaction | null }>();
  const now = useRef(dated);
  now.current = dated;
  const key = dated && `${dated.key} ${account}`;
  /** In view for `DATED_LINE_AFTER_MS`. */
  const [settled, setSettled] = useState(false);
  useEffect(() => {
    if (!shown) return undefined;
    const timer = window.setTimeout(() => setSettled(true), DATED_LINE_AFTER_MS);
    return () => {
      window.clearTimeout(timer);
      setSettled(false);
    };
  }, [shown]);
  /** The date whose line has waited long enough here. */
  const [waited, setWaited] = useState<string | null>(null);
  const offered = worn?.says !== undefined;
  useEffect(() => {
    if (!offered) return undefined;
    const timer = window.setTimeout(() => setWaited(key), MOMENT_WAITS_MS);
    return () => window.clearTimeout(timer);
  }, [offered, key]);
  useEffect(() => {
    const { current } = now;
    if (!current || key === null) {
      setWorn(null);
      return;
    }
    const { wear, line } = current;
    if (made.current?.key !== key) {
      const speaks: NimboReaction | null = line
        ? { ...wear, says: line.says(), onSaid: () => noteSeen(account, line.said) }
        : null;
      made.current = { key, quiet: wear, speaks };
    }
    const { quiet, speaks } = made.current;
    const offers = shown && settled && waited !== key;
    const seen = offers && speaks && line ? recallSeen(account) : null;
    setWorn(seen && !line!.wasSaid(seen) ? speaks : quiet);
  }, [key, shown, settled, account, waited]);
  return worn;
}
