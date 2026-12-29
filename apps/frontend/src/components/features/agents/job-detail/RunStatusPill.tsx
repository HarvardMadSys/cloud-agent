'use client';

import { useState } from 'react';
import { useT } from '@/components/providers';
import { CrossfadeLabel, useHeldState } from '@/components/ui/CrossfadeLabel';
import { useNow } from '@/lib/useNow';
import {
  isLiveRunState,
  RUN_STATE_LABELS,
  runClock,
  runElapsed,
  type RunState,
  type RunTimeJob,
} from '../runState';
import { RUN_STATE_TONES, TONE_FILL } from '../stateTones';

/** "2m 05s" while the seconds tick, so that the pill does not change width twice a minute. */
const steadySeconds = (clock: string) => clock.replace(/m (?=\ds$)/, 'm 0');

/**
 * The run's state in the task header, and how long it has taken, which stands at the pill's end.
 * While the run is live, the state has the room of the longest that a working run goes back to, so
 * the pill keeps its width from one to the other. It changes only as the time gains or loses a
 * part or a digit, as at 1m, 10m and 1h; once the run has ended, it is as wide as its words. Not a
 * live region: the transcript's status line announces what the agent does. In a header narrower
 * than 42rem it shows the time while the run is live, and the state once it has ended
 * (`agent-conversation-status` in `task-header.css`).
 */
export function RunStatusPill({
  job,
  run: state,
}: {
  job: RunTimeJob & { id: string };
  run: RunState;
}) {
  const t = useT();
  // A state passed through is said long enough to read; one the run ends in, at once.
  const run = useHeldState(state, `${job.id}:${state}`, !isLiveRunState(state));
  const live = isLiveRunState(run);
  const now = useNow(live);
  // When the page first saw this run, for a row that does not say when it started.
  const [observed, setObserved] = useState(() => ({ id: job.id, at: Date.now() }));
  if (observed.id !== job.id) setObserved({ id: job.id, at: Date.now() });
  const elapsed = runElapsed(job, run, now, observed.at);
  const label = t(RUN_STATE_LABELS[run]);
  const clock = elapsed === undefined ? undefined : runClock(elapsed);
  return (
    <span
      role="group"
      aria-label={t('runState.region')}
      title={clock ? `${label} · ${clock}` : label}
      data-live={live}
      className="agent-conversation-status inline-flex h-6 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full bg-surface-muted pl-2 pr-2.5 text-xs text-foreground ring-1 ring-inset ring-border/70"
    >
      <span
        aria-hidden="true"
        className={`h-2 w-2 shrink-0 rounded-full transition-colors duration-gentle ${TONE_FILL[RUN_STATE_TONES[run]]} ${
          live ? 'ui-pulse motion-reduce:animate-none' : ''
        }`}
      />
      {/* One state's words fade into the next's while the dot's colour eases to
          it. The time beside them is left alone. */}
      <CrossfadeLabel
        id={run}
        className={`agent-conversation-state ${live && clock ? 'agent-conversation-label' : ''}`}
      >
        {label}
      </CrossfadeLabel>
      {clock ? (
        <>
          {' '}
          <span
            className={`agent-conversation-clock tabular-nums text-muted ${live ? '' : 'agent-conversation-label'}`}
          >
            {live ? steadySeconds(clock) : clock}
          </span>
        </>
      ) : null}
    </span>
  );
}
