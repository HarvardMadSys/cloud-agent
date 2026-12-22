'use client';

// The step in progress, at the end of the step list. A running call or a
// streaming answer usually is the list's last row already; that row then counts
// the time (`runningStepKey`), and this one only tells screen readers and shows
// a call's latest output. In every other phase, such as thinking, setup or
// finishing, this is a row of its own.

import {
  ActivityTimer,
  LatestOutput,
  liveStatusOf,
  StatusWords,
  type LiveStatus,
} from '../conversation/LiveAgentStatus';
import type { RunState } from '../runState';
import type { AgentJob } from '../types';
import type { TrajectoryStep } from './trajectorySteps';

/** The newest run, while the page has one to report on. */
export interface TrajectoryLive {
  job: AgentJob;
  /** Where the run stands (`runState`). */
  run: RunState;
}

/** What the run is doing now, or null when it is over or says nothing. */
export function trajectoryLiveStatus(live: TrajectoryLive | undefined): LiveStatus | null {
  return live?.job.state === 'running' ? liveStatusOf(live.job, live.run) : null;
}

/** The key of the list's `last` step when it is the one `status` describes. */
export function runningStepKey(
  status: LiveStatus | null,
  jobId: string | undefined,
  last: TrajectoryStep | undefined,
): string | null {
  if (!status || !last || last.jobId !== jobId || last.status !== 'waiting') return null;
  const same = status.tool
    ? last.callId !== undefined && last.callId === status.tool.call.id
    : status.said === 'liveStatus.receiving' && last.kind === 'assistant';
  return same ? last.key : null;
}

/**
 * The step in progress and from when its time counts, when it is the last of
 * the `shown` steps and has a row (`drawn`): in a folded section it has none.
 */
export function runningRow(
  status: LiveStatus | null,
  live: TrajectoryLive | undefined,
  shown: readonly TrajectoryStep[],
  drawn: readonly TrajectoryStep[],
): { key: string; startedAt?: string } | null {
  const last = shown.at(-1);
  const key = last === drawn.at(-1) ? runningStepKey(status, live?.job.id, last) : null;
  return status && key !== null ? { key, startedAt: status.startedAt } : null;
}

/** Marks what is going on now. */
export function RunningDot() {
  return (
    <span
      aria-hidden="true"
      className="inline-block h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-blue-500 motion-reduce:animate-none"
    />
  );
}

export function TrajectoryLiveRow({
  status,
  onStepRow,
}: {
  status: LiveStatus;
  /** The step's own row, just above, shows what this one would. */
  onStepRow: boolean;
}) {
  const { said, agent, tool, startedAt, activity } = status;
  // Under its step's row it covers that row's border: the list's edge follows.
  const look = onStepRow ? '-mt-px' : 'py-1.5 leading-5 text-gray-600 dark:text-gray-300';
  return (
    <div data-live-row={onStepRow ? 'step' : 'own'} className={`relative px-3 text-[12px] ${look}`}>
      <div className={onStepRow ? 'sr-only' : 'flex items-center gap-2 pl-2'}>
        <RunningDot />
        <StatusWords said={said} agent={agent} tool={tool} />
        <span className="ml-auto text-muted">
          <ActivityTimer key={activity.join(':')} startedAt={startedAt} />
        </span>
      </div>
      {tool?.output ? (
        <div className="pb-1.5">
          <LatestOutput output={tool.output} />
        </div>
      ) : null}
    </div>
  );
}
