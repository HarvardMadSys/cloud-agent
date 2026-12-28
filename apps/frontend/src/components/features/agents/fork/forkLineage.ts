// A fork copies the turns up to its fork point as rows of its own (`forked_from_job_id`) but not
// their events, which stay with the task that ran them: for a fork of a fork, the earliest ones
// are in the first task of the chain.

import type { AgentJobApi, AgentThreadEventApi } from '@/lib/api/agents';
import type { TrajectoryStep, TurnContext } from '../trajectory/trajectorySteps';
import type { AgentJob } from '../types';

/** How far up a chain of forks the trajectory reads inherited steps. */
export const MAX_FORK_DEPTH = 4;

export interface ForkParent {
  anchorJobId: string;
  turnNo: number;
  title?: string;
  /** The sandbox that task works in, once it is known. */
  sandboxId?: string;
  /** `missing`: that task was deleted. */
  state: 'loading' | 'ready' | 'missing' | 'failed';
}

/** `partial`: an earlier task in the chain could not be read, or is past `MAX_FORK_DEPTH`. */
export interface InheritedSteps {
  status: 'idle' | 'loading' | 'ready' | 'partial' | 'failed';
  steps: TrajectoryStep[];
  retry?: () => void;
}

type ThreadRow = Pick<
  AgentJobApi,
  'id' | 'turn_no' | 'task_prompt' | 'created_at' | 'forked_from_job_id'
>;

export function copiedRows<T extends ThreadRow>(rows: readonly T[]): T[] {
  return rows
    .filter((row) => Boolean(row.forked_from_job_id))
    .sort((left, right) => left.turn_no - right.turn_no);
}

/**
 * The turn a fork was made from, or undefined for a task that is not a fork. The membership names
 * it; without one, the newest copied row does.
 */
export function forkAnchorOf(
  job: Pick<AgentJob, 'forkSourceJobId'>,
  copied: readonly ThreadRow[],
): string | undefined {
  return job.forkSourceJobId ?? copied.at(-1)?.forked_from_job_id ?? undefined;
}

/** The events a task's thread holds for its own turns up to `through`. */
export function inheritedEvents(
  events: readonly AgentThreadEventApi[],
  through: number,
): AgentThreadEventApi[] {
  return events.filter((event) => event.turn_no <= through);
}

/** The prompts of the inherited turns, each named by the turn that ran it. */
export function inheritedContext(
  copied: readonly ThreadRow[],
  events: readonly AgentThreadEventApi[],
): TurnContext {
  const ranBy = new Map(events.map((event) => [event.turn_no, event.job_id]));
  return {
    isAttemptActive: () => false,
    inputs: copied.flatMap((row) => {
      if (typeof row.task_prompt !== 'string') return [];
      const jobId = ranBy.get(row.turn_no) ?? row.forked_from_job_id ?? row.id;
      return [{ jobId, turnNo: row.turn_no, text: row.task_prompt, at: row.created_at ?? null }];
    }),
  };
}

/**
 * The inherited steps, then the fork's own. The copied rows' prompts are already in the inherited
 * steps.
 */
export function withInheritedSteps(
  own: readonly TrajectoryStep[],
  inherited: readonly TrajectoryStep[],
  copiedJobIds: ReadonlySet<string>,
): TrajectoryStep[] {
  return [...inherited, ...own.filter((step) => !copiedJobIds.has(step.jobId))];
}
