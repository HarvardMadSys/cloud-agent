// A fork copies the turns up to its fork point as rows of its own (`forked_from_job_id`) but not
// what they did, which stays with the task that ran them: for a fork of a fork, the earliest turns
// are in the first task of the chain.

import type { AgentJobApi } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/trajectory/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import {
  createStepsReader,
  type StepTurn,
  type TrajectoryStep,
} from '../trajectory/trajectorySteps';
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

type ThreadRow = StepTurn & Pick<AgentJobApi, 'forked_from_job_id'>;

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

/** The steps of the inherited turns. A copied row stands for the turn that ran it. */
export function inheritedSteps(
  attempts: readonly AttemptLog[],
  copied: readonly ThreadRow[],
): TrajectoryStep[] {
  const ranBy = new Map(attempts.map((attempt) => [attempt.turn_no, attempt.job_id]));
  const rows = copied.map((row) => ({
    ...row,
    id: ranBy.get(row.turn_no) ?? row.forked_from_job_id ?? row.id,
  }));
  return createStepsReader()(withRead(NO_TRAJECTORY, attempts), rows);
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
