'use client';

import { useT } from '@/components/providers';
import { TONE_FILL, TONE_GROUND } from '@/design/colors/states';
import { CrossfadeLabel } from '@/components/ui/CrossfadeLabel';
import type { RunState, RunTimeJob } from '../runState';
import { RUN_STATE_TONES } from '../stateTones';
import { useFirstSeen, useRunStatus } from './useRunStatus';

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
  const { run, live, label, clock, shownClock } = useRunStatus(job, state, useFirstSeen(job.id));
  return (
    <span
      role="group"
      aria-label={t('runState.region')}
      title={clock ? `${label} · ${clock}` : label}
      data-live={live}
      className={`agent-conversation-status inline-flex h-6 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full pl-2 pr-2.5 text-xs text-foreground ring-1 ring-inset ring-border/70 transition-colors duration-gentle ${TONE_GROUND[RUN_STATE_TONES[run]]}`}
    >
      <span
        aria-hidden="true"
        className={`h-2 w-2 shrink-0 rounded-full transition-colors duration-gentle forced-colors:bg-[CanvasText] ${TONE_FILL[RUN_STATE_TONES[run]]} ${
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
            {shownClock}
          </span>
        </>
      ) : null}
    </span>
  );
}
