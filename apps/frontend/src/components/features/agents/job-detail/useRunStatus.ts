'use client';

import { useState } from 'react';
import { useT } from '@/components/providers';
import { useHeldState } from '@/components/ui/CrossfadeLabel';
import { formatDuration, runClock } from '@/lib/metricFormat';
import { useNow } from '@/lib/useNow';
import {
  isLiveRunState,
  RUN_STATE_LABELS,
  runElapsed,
  type RunState,
  type RunTimeJob,
} from '../runState';

/** "2m 05s" while the seconds tick, so that the text does not change width twice a minute. */
const steadySeconds = (clock: string) => clock.replace(/m (?=\ds$)/, 'm 0');

/** When the page first saw this run, for a row that does not say when it started. */
export function useFirstSeen(id: string): number {
  const [seen, setSeen] = useState(() => ({ id, at: Date.now() }));
  if (seen.id !== id) setSeen({ id, at: Date.now() });
  return seen.at;
}

/** What the task's header says of the shown turn's run: its state, and how long it has taken. */
export function useRunStatus(job: RunTimeJob & { id: string }, state: RunState, seenAt: number) {
  const t = useT();
  // A state passed through is said long enough to read; one the run ends in, at once.
  const run = useHeldState(state, `${job.id}:${state}`, !isLiveRunState(state));
  const live = isLiveRunState(run);
  const now = useNow(live);
  const elapsed = runElapsed(job, run, now, seenAt);
  // Once the run has ended its time is the recorded one, as the run's details say it.
  const say = live ? runClock : formatDuration;
  const clock = elapsed === undefined ? undefined : (say(elapsed) ?? undefined);
  return {
    run,
    live,
    label: t(RUN_STATE_LABELS[run]),
    clock,
    /** The same for the page, where the seconds tick. */
    shownClock: clock && live ? steadySeconds(clock) : clock,
  };
}
