'use client';

import { useEffect, useRef } from 'react';
import { hop } from '../hop';
import { BAND, useNimboMoment, type NimboReaction } from '../reactions';
import { noteSeen, oneOf, type NimboSeen } from '../seen';
import { useTaskList } from '../useTaskList';
import type { NimboRoom } from '.';

const HOUR_MS = 60 * 60_000;
const DAY_MS = 24 * HOUR_MS;
/** Away for this many full days, the reader is greeted on the way back. */
export const BACK_AFTER_DAYS = 3;
/** From this many days on it no longer says the number. */
export const LONG_AWAY_DAYS = 30;
/** The numbers of tasks it cheers. */
export const MILESTONES = [10, 50, 100, 500, 1_000];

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

/**
 * How Nimbo greets the reader who arrives at New task, at most once for each time the page opens:
 * back after days away, at a round number of tasks, or, the first time it sees an account that
 * has a task, by saying who it is. A newcomer still has the first steps on the page, and is left
 * to them.
 *
 * An arrival is the page opening in view, a tab coming back into view, or the page being used
 * again. The reader was away while neither New task was visited nor a task in the list moved.
 * The time of the last visit is kept for each account in this browser, and moved at most once an
 * hour while the page is in use. What it said is remembered when it is said, so a greeting that
 * had to wait too long comes at the next arrival.
 */
export function useArrival({ account }: NimboRoom): NimboReaction | null {
  const [moment, fire] = useNimboMoment();
  const list = useTaskList();
  const known = useRef(list);
  known.current = list;
  const arrive = useRef(() => {});

  useEffect(() => {
    /** When the visit was last looked at, so that a key pressed costs nothing. */
    let looked = -Infinity;
    /** It has greeted the reader since the page opened, and says no second greeting on top. */
    let greeted = false;
    /** The tasks have been weighed, which is done once for each time the page opens. */
    let weighed = false;
    /** How long the reader had not visited, while the task list is not known yet. */
    let away: { ms: number; at: number } | null = null;

    const remember = (change: (seen: NimboSeen) => NimboSeen) => () => noteSeen(account, change);
    // All above the glad face of `backAfterAway`, which the same return to a hidden tab brings.
    const greet = (greeting: NimboReaction) => {
      greeted = true;
      fire(greeting);
      if (greeting.mood === 'cheering') hop();
    };

    /** Greets the reader back, if no task moved in those days either. */
    const back = () => {
      const list = known.current;
      if (!away || !list) return;
      const days = Math.floor(Math.min(away.ms, away.at - list.activeAt) / DAY_MS);
      away = null;
      if (days < BACK_AFTER_DAYS) return;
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
        onSaid: remember((seen) => (seen.hello ? seen : { ...seen, hello: true })),
      });
    };

    const visit = (seen: NimboSeen, now: number): NimboSeen => {
      const since = seen.visit === undefined ? undefined : now - seen.visit;
      // A clock that was set back counts as a visit, never as an absence.
      if (since !== undefined && since >= 0 && since < HOUR_MS) return seen;
      if (since !== undefined && since >= BACK_AFTER_DAYS * DAY_MS) away = { ms: since, at: now };
      return { ...seen, visit: now };
    };

    const count = (seen: NimboSeen): NimboSeen => {
      const list = known.current;
      if (!list || weighed) return seen;
      weighed = true;
      const reached = milestoneOf(list.count);
      // What was passed before it started to count is noted without a word.
      const cheered = seen.milestone ?? reached;
      const noted = seen.milestone === undefined ? { ...seen, milestone: reached } : seen;
      if (greeted) return noted;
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
      const waits = known.current !== undefined && (!weighed || away !== null);
      if (!waits && now >= looked && now - looked < HOUR_MS) return;
      looked = now;
      noteSeen(account, (seen) => {
        const visited = visit(seen, now);
        back();
        return count(visited);
      });
    };
    const used = () => arrive.current();
    used();
    document.addEventListener('visibilitychange', used);
    window.addEventListener('click', used);
    window.addEventListener('keydown', used);
    return () => {
      arrive.current = () => {};
      document.removeEventListener('visibilitychange', used);
      window.removeEventListener('click', used);
      window.removeEventListener('keydown', used);
    };
  }, [fire, account]);

  useEffect(() => {
    if (list) arrive.current();
  }, [list]);

  return moment;
}
