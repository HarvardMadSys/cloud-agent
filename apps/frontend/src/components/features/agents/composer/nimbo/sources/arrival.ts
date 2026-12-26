'use client';

import { useEffect, useRef } from 'react';
import { hop } from '../hop';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';
import { noteSeen, oneOf, type NimboSeen } from '../seen';
import { useTaskList, type TaskListFacts } from '../useTaskList';
import type { NimboRoom } from '.';

const HOUR_MS = 60 * 60_000;
const DAY_MS = 24 * HOUR_MS;
/** Away for this many full days, the reader is greeted on the way back. */
export const BACK_AFTER_DAYS = 3;
/** From this many days on it no longer says the number. */
export const LONG_AWAY_DAYS = 30;
/** The numbers of tasks it cheers. */
export const MILESTONES = [10, 50, 100, 500, 1_000];

/** How long a tab that comes back into view waits for the sidebar to read the list again. */
export const LIST_READ_AGAIN_MS = 4_000;

const CHEER_MS = 2_400;
const RAINBOW_MS = 4_000;
const BACK_LINES = [
  'nimbo.time.back.quiet',
  'nimbo.time.back.spot',
  'nimbo.time.back.scarf',
] as const;
const LONG_LINES = ['nimbo.time.back.drifted', 'nimbo.time.back.sky'] as const;

/** The highest of `MILESTONES` that `tasks` has reached, or 0. */
export const milestoneOf = (tasks: number) =>
  MILESTONES.reduce((reached, mark) => (tasks >= mark ? mark : reached), 0);

/** What an arrival has found since the page opened. */
interface Arrival {
  /** When the visit was last looked at, so that a key pressed costs nothing. */
  looked: number;
  /** It has greeted the reader, and says no second greeting on top. */
  greeted: boolean;
  /** The tasks have been weighed, which is done once for each time the page opens. */
  weighed: boolean;
  /** The page has been arrived at before. */
  open: boolean;
  /**
   * How long the reader had not visited, until the task list says whether a task moved in that
   * time. After the page has opened that takes a list read since: `stale` is the one from before.
   */
  away: { ms: number; at: number; stale?: TaskListFacts } | null;
}

/**
 * How Nimbo greets the reader who arrives at New task, at most once for each time the page opens:
 * back after days away, at a round number of tasks, or, the first time it sees an account that
 * has a task, by saying who it is. A newcomer still has the first steps on the page, and is left
 * to them.
 *
 * An arrival is the page opening in view, a tab coming back into view, or the page being used
 * again. The reader was away while neither New task was visited nor a task in the list moved.
 * The time of the last visit is kept for each account in this browser, and moved at most once an
 * hour while the page is in use. Whatever it says is remembered when it is said, the visit after
 * days away too, so a greeting that had to wait too long comes again.
 */
export function useArrival({ account }: NimboRoom): NimboReaction | null {
  const [moment, fire] = useNimboMoment();
  const list = useTaskList();
  const known = useRef(list);
  known.current = list;
  const found = useRef<Arrival>({
    looked: -Infinity,
    greeted: false,
    weighed: false,
    open: false,
    away: null,
  }).current;
  const arrive = useRef(() => {});

  useEffect(() => {
    let settles = 0;
    const settle = () => {
      if (found.away) found.away.stale = undefined;
      arrive.current();
    };
    const remember = (change: (seen: NimboSeen) => NimboSeen) => () => noteSeen(account, change);
    // All above the glad face of `backAfterAway`, which the same return to a hidden tab brings.
    const greet = (greeting: NimboReaction) => {
      found.greeted = true;
      fire(greeting);
      if (greeting.mood === 'cheering') hop();
    };

    /** Notes the visit, or how long the reader had not come. */
    const visit = (seen: NimboSeen, now: number): NimboSeen => {
      const since = seen.visit === undefined ? undefined : now - seen.visit;
      // A clock that was set back counts as a visit, never as an absence.
      if (since !== undefined && since >= 0 && since < HOUR_MS) return seen;
      if (since === undefined || since < BACK_AFTER_DAYS * DAY_MS) return { ...seen, visit: now };
      if (found.away) return seen;
      found.away = { ms: since, at: now, stale: found.open ? known.current : undefined };
      // The sidebar reads the list again on the way back if anything moved meanwhile. With no
      // new answer by then, the one it has stands.
      if (found.away.stale) settles = window.setTimeout(settle, LIST_READ_AGAIN_MS);
      return seen;
    };

    /** Greets the reader back, if no task moved in those days either. */
    const back = (seen: NimboSeen): NimboSeen => {
      const { away } = found;
      const list = known.current;
      if (!away || !list || list === away.stale) return seen;
      found.away = null;
      const days = Math.floor(Math.min(away.ms, away.at - list.activeAt) / DAY_MS);
      if (days < BACK_AFTER_DAYS) return { ...seen, visit: away.at };
      const long = days >= LONG_AWAY_DAYS;
      greet({
        id: 'time.back',
        mood: 'cheering',
        moodMs: CHEER_MS,
        says: oneOf(long ? LONG_LINES : BACK_LINES),
        values: long ? undefined : { n: days },
        priority: BAND.GREETING + 20,
        repeats: true,
        // It has met the reader, then.
        onSaid: remember((kept) => ({ ...kept, visit: Date.now(), hello: true })),
      });
      return seen;
    };

    const count = (seen: NimboSeen): NimboSeen => {
      const list = known.current;
      if (!list || found.weighed) return seen;
      found.weighed = true;
      const reached = milestoneOf(list.count);
      // What was passed before it started to count is noted without a word.
      const cheered = seen.milestone ?? reached;
      const noted = seen.milestone === undefined ? { ...seen, milestone: reached } : seen;
      if (found.greeted || found.away) return noted;
      if (reached > cheered) {
        greet({
          id: `time.milestone.${reached}`,
          mood: 'rainbow',
          moodMs: RAINBOW_MS,
          says: 'nimbo.time.milestone',
          values: { n: reached.toLocaleString('en-US') },
          priority: BAND.GREETING + 10,
          onSaid: remember((kept) => ({ ...kept, milestone: reached })),
        });
      } else if (!seen.hello && list.count > 0) {
        greet({
          id: 'time.hello',
          mood: 'happy',
          moodMs: CHEER_MS,
          says: 'nimbo.time.hello',
          priority: BAND.GREETING + 10,
          onSaid: remember((kept) => ({ ...kept, hello: true })),
        });
      }
      return noted;
    };

    arrive.current = () => {
      if (document.hidden) return;
      const now = Date.now();
      const waits = known.current !== undefined && (!found.weighed || found.away !== null);
      if (!waits && now >= found.looked && now - found.looked < HOUR_MS) return;
      found.looked = now;
      noteSeen(account, (seen) => count(back(visit(seen, now))));
      found.open = true;
    };
    const used = () => arrive.current();
    used();
    document.addEventListener('visibilitychange', used);
    window.addEventListener('click', used);
    window.addEventListener('keydown', used);
    return () => {
      arrive.current = () => {};
      window.clearTimeout(settles);
      document.removeEventListener('visibilitychange', used);
      window.removeEventListener('click', used);
      window.removeEventListener('keydown', used);
    };
  }, [fire, account, found]);

  useEffect(() => {
    if (list) arrive.current();
  }, [list]);

  return moment;
}
