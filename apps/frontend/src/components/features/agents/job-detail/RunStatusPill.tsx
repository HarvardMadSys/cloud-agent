'use client';

import { useState } from 'react';
import { useT } from '@/components/providers';
import { useNow } from '@/lib/useNow';
import {
  isLiveRunState,
  RUN_STATE_LABELS,
  runClock,
  runElapsed,
  type RunState,
  type RunTimeJob,
} from '../runState';
import { useChanged } from '../conversation/useArrivals';
import { RUN_STATE_TONES, TONE_FILL } from '../stateTones';

/**
 * The run's state in the task header, and how long it has taken: one pill,
 * the same state the transcript's status line and the sidebar read
 * (`runState`). Its dot has the colour the sidebar row's icon has for the
 * state (`stateTones`). While the run is live its time counts up each second
 * and its dot pulses, except where the reader asked for reduced motion. It is
 * not a live region: the transcript's status line announces what the agent
 * does.
 *
 * The pill keeps one width whatever it says, so the title does not move as
 * the run goes from Thinking to Running tool. In a header narrower than 42rem
 * it shows what changes: the time while the run is live, and the state once it
 * has ended. The rest stays its accessible text and its tooltip
 * (`agent-conversation-status` in `globals.css`).
 */
export function RunStatusPill({ job, run }: { job: RunTimeJob & { id: string }; run: RunState }) {
  const t = useT();
  const live = isLiveRunState(run);
  const now = useNow(live);
  // When the page first saw this run, for a row that does not say when it started.
  const [observed, setObserved] = useState(() => ({ id: job.id, at: Date.now() }));
  if (observed.id !== job.id) setObserved({ id: job.id, at: Date.now() });
  const elapsed = runElapsed(job, run, now, observed.at);
  const label = t(RUN_STATE_LABELS[run]);
  const clock = elapsed === undefined ? undefined : runClock(elapsed);
  // A state the run moves to fades in, and the dot's colour eases to it; the
  // state the page opens on is simply there. The time beside it is left alone.
  const moved = useChanged(run);
  return (
    <span
      role="group"
      aria-label={t('runState.region')}
      title={clock ? `${label} · ${clock}` : label}
      className="agent-conversation-status inline-flex h-6 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full bg-surface-muted px-2 text-xs text-foreground ring-1 ring-inset ring-border/70"
    >
      <span
        aria-hidden="true"
        className={`h-2 w-2 shrink-0 rounded-full transition-colors duration-gentle ${TONE_FILL[RUN_STATE_TONES[run]]} ${
          live ? 'ui-pulse motion-reduce:animate-none' : ''
        }`}
      />
      <span
        key={run}
        className={
          [live && clock ? 'agent-conversation-label' : '', moved ? 'ui-enter' : '']
            .filter(Boolean)
            .join(' ') || undefined
        }
      >
        {label}
      </span>
      {clock ? (
        <>
          {/* Below 42rem only one of the two shows, so the dot between them goes too. */}
          <span aria-hidden="true" className="agent-conversation-label text-muted">
            ·
          </span>
          <span className={`tabular-nums text-muted ${live ? '' : 'agent-conversation-label'}`}>
            {clock}
          </span>
        </>
      ) : null}
    </span>
  );
}
