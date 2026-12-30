'use client';

import { AppRouterContext } from 'next/dist/shared/lib/app-router-context.shared-runtime';
import { useCallback, useContext, useEffect, useRef, useState } from 'react';
import { cutText } from '@/lib/cutText';
import { useAgentReads } from '../../../AgentReadProvider';
import { onAgentRecordsChanged } from '../../../pushedRecords';
import {
  noteKeptTasks,
  onOwnTaskEnded,
  useRunningTasks,
  type KeptTask,
  type OwnTask,
} from '../ownTasks';
import { taskPath } from '@/components/features/agents/turnAddress';
import { useTaskMove } from '../../../taskMove';
import { BAND, type NimboReaction } from '../reactions';

/** Tasks that end within this of each other are told in one line. */
export const ENDED_TOGETHER_MS = 400;
/** A line about ended tasks waits this long for its turn, behind another line. */
export const ENDED_WAITS_MS = 15_000;
/** A title wider than this is cut. A letter is one wide; a Chinese, Japanese or Korean one, two. */
export const TITLE_LETTERS = 28;
const WIDE =
  /[\u1100-\u115f\u2e80-\ua4cf\uac00-\ud7a3\uf900-\ufaff\ufe30-\ufe4f\uff00-\uff60\uffe0-\uffe6]/;
/** How many of the tasks the page keeps are looked at: all it keeps (`SHOWN_TASKS_MAX`). */
const KEPT_MAX = 20;
/**
 * The page reads a task again a moment after it has changed, and the tasks at the top of the list
 * a moment after it opens: what it keeps is looked at again this long after each.
 */
export const KEPT_AGAIN_MS = [2_000, 10_000];

/** It juggles one ball for each running task, up to this many. */
export const BALLS_MAX = 3;

function shortTitle(title: string): string {
  let [wide, fits] = [0, 0];
  for (let at = 0; at < title.length; at += 1) {
    wide += WIDE.test(title[at]!) ? 2 : 1;
    // What fits beside the ellipsis that takes the place of the rest.
    if (wide < TITLE_LETTERS) fits = at + 1;
  }
  return wide > TITLE_LETTERS ? `${cutText(title, fits).trimEnd()}…` : title;
}

/** What to say of tasks that ended together, the most recent last. A failure comes first. */
export function endedLine(
  ended: OwnTask[],
): Pick<NimboReaction, 'mood' | 'moodMs' | 'says' | 'values'> & { opens: OwnTask } {
  const failed = ended.filter((task) => task.state === 'failed');
  const told = failed.length > 0 ? failed : ended;
  const opens = told[told.length - 1];
  const title = shortTitle(opens.title?.trim() ?? '');
  const look =
    failed.length > 0
      ? ({ mood: 'sad', moodMs: 2_400 } as const)
      : ({ mood: 'happy', moodMs: 1_800 } as const);
  if (told.length > 1) {
    const says = failed.length > 0 ? 'nimbo.task.manyFailed' : 'nimbo.task.manyDone';
    return { ...look, says, values: { n: told.length }, opens };
  }
  if (!title) {
    return {
      ...look,
      says: failed.length > 0 ? 'nimbo.task.oneFailed' : 'nimbo.task.oneDone',
      opens,
    };
  }
  const says = failed.length > 0 ? 'nimbo.task.failed' : 'nimbo.task.done';
  return { ...look, says, values: { title }, opens };
}

/**
 * Nimbo tells of a task that finished or failed while this page was open, and its line opens that
 * task. One the owner stopped is not told, and nothing is while a task is being started: that one
 * is opened anyway.
 */
export function useTasksEnded(
  account: string | undefined,
  starting: boolean,
): NimboReaction | null {
  // As `useGoToTask` goes to a task, but with the router taken from its context: `useRouter`
  // throws where there is none, and a source must never cost the page it is drawn on.
  const router = useContext(AppRouterContext);
  const move = useTaskMove();
  const goToTask = useCallback(
    (to: Parameters<typeof move>[0]) => {
      if (!move(to)) router?.push(taskPath(to.jobId));
    },
    [move, router],
  );
  const { shownTasks } = useAgentReads();
  const [told, setTold] = useState<NimboReaction | null>(null);
  const quiet = useRef(starting);
  quiet.current = starting;
  // What the page keeps of the owner's tasks is in its memory, and has no way to tell of a change.
  useEffect(() => {
    let timers: number[] = [];
    const look = () => {
      const kept = shownTasks.recent(KEPT_MAX).map((jobId) => shownTasks.get(jobId));
      noteKeptTasks(
        account,
        kept.filter((task): task is NonNullable<typeof task> => task !== undefined) as KeptTask[],
      );
    };
    const lookAgain = () => {
      timers.forEach((timer) => window.clearTimeout(timer));
      timers = KEPT_AGAIN_MS.map((ms) => window.setTimeout(look, ms));
    };
    const shown = () => {
      if (!document.hidden) look();
    };
    look();
    lookAgain();
    const unlisten = onAgentRecordsChanged(lookAgain);
    document.addEventListener('visibilitychange', shown);
    return () => {
      unlisten();
      timers.forEach((timer) => window.clearTimeout(timer));
      document.removeEventListener('visibilitychange', shown);
    };
  }, [account, shownTasks]);
  useEffect(() => {
    let ended: OwnTask[] = [];
    /** A list read after a push can show the same end again. */
    const seen = new Set<string>();
    let gather: number | undefined;
    let drop: number | undefined;
    const tell = () => {
      gather = undefined;
      const { opens, ...line } = endedLine(ended);
      ended = [];
      const stay = () => {
        window.clearTimeout(drop);
        drop = window.setTimeout(() => setTold(null), ENDED_WAITS_MS);
      };
      setTold({
        id: 'task.ended',
        ...line,
        informs: true,
        repeats: true,
        priority: BAND.SERVICE + 40,
        // Said after a wait, it stays for its mood, which comes with its line (`reactions.ts`).
        onSaid: stay,
        onPress: () =>
          goToTask({ jobId: opens.jobId, threadId: opens.threadId, title: opens.title }),
      });
      stay();
    };
    const unlisten = onOwnTaskEnded((task) => {
      if (quiet.current || task.state === 'stopped' || seen.has(task.jobId)) return;
      seen.add(task.jobId);
      ended.push(task);
      gather ??= window.setTimeout(tell, ENDED_TOGETHER_MS);
    });
    return () => {
      unlisten();
      window.clearTimeout(gather);
      window.clearTimeout(drop);
    };
  }, [goToTask]);
  // Dropped for good: one that came back after a failed start would be said a second time.
  useEffect(() => {
    if (starting) setTold(null);
  }, [starting]);
  return starting ? null : told;
}

const JUGGLES: NimboReaction[] = [1, 2, 3].map((balls) => ({
  id: 'task.running',
  wears: `juggling${balls}`,
  priority: BAND.AMBIENT + 50,
}));

/** While tasks of the owner run, Nimbo juggles a ball for each, up to three. It says nothing. */
export function useJuggling(): NimboReaction | null {
  const running = useRunningTasks();
  return running > 0 ? JUGGLES[Math.min(running, BALLS_MAX) - 1] : null;
}
