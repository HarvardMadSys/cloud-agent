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

/** The dot's colour for each state; the live ones pulse. */
const DOTS: Record<RunState, string> = {
  queued: 'bg-muted',
  settingUp: 'bg-status-info',
  starting: 'bg-status-info',
  awaitingFirst: 'bg-status-info',
  thinking: 'bg-status-info',
  runningTool: 'bg-status-info',
  finishing: 'bg-status-info',
  stopping: 'bg-muted',
  done: 'bg-status-success',
  stopped: 'bg-muted',
  failed: 'bg-status-error',
};

/**
 * The run's state in the task header, and how long it has taken: one pill,
 * the same state the transcript's status line and the sidebar read
 * (`runState`). While the run is live its time counts up each second and its
 * dot pulses, except where the reader asked for reduced motion. It is not a
 * live region: the transcript's status line announces what the agent does.
 *
 * Below 900px, where the title can wrap, the pill keeps one width whatever it
 * says, so the title does not move as the run goes from Thinking to Running
 * tool. Below 42rem it shows what changes: the time while the run is live, and
 * the state once it has ended. The rest stays its accessible text and its
 * tooltip (`agent-conversation-status` in `globals.css`).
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
  return (
    <span
      role="group"
      aria-label={t('runState.region')}
      title={clock ? `${label} · ${clock}` : label}
      className="agent-conversation-status inline-flex h-6 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full bg-surface-muted px-2 text-xs text-foreground ring-1 ring-inset ring-border/70"
    >
      <span
        aria-hidden="true"
        className={`h-2 w-2 shrink-0 rounded-full ${DOTS[run]} ${
          live ? 'animate-pulse motion-reduce:animate-none' : ''
        }`}
      />
      <span className={live && clock ? 'agent-conversation-label' : undefined}>{label}</span>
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
