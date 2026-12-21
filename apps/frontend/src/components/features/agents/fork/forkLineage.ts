// Where a fork came from, and the steps it continues from.
//
// A fork copies the turns up to its fork point as rows of its own
// (`forked_from_job_id`) but not their events, which stay with the task that
// ran them. A fork of a fork copies rows that are copies too, so the events of
// its earliest turns are in the first task of the chain. These helpers read
// what the fork's own rows say; `useForkLineage` reads the rest.

import type { AgentJobApi, AgentThreadEventApi } from '@/lib/api/agents';
import type { TrajectoryStep, TurnContext } from '../trajectory/trajectorySteps';
import type { AgentJob } from '../types';

/** How far up a chain of forks the trajectory reads inherited steps. */
export const MAX_FORK_DEPTH = 4;

/** The task a fork came from, as far as the page knows it. */
export interface ForkParent {
  /** The turn the fork was made from, in that task. */
  anchorJobId: string;
  /** The last turn the fork copied. */
  turnNo: number;
  /** Absent until it is read, and when it cannot be. */
  title?: string;
  /** `missing`: that task was deleted. */
  state: 'loading' | 'ready' | 'missing' | 'failed';
}

/**
 * The steps a fork continues from, read from the tasks that ran them.
 * `partial`: an earlier task in the chain of forks could not be read, or is
 * past `MAX_FORK_DEPTH`, so the earliest steps are missing.
 */
export interface InheritedSteps {
  status: 'idle' | 'loading' | 'ready' | 'partial' | 'failed';
  steps: TrajectoryStep[];
  /** Read them again, after a read that failed. */
  retry?: () => void;
}

type ThreadRow = Pick<
  AgentJobApi,
  'id' | 'turn_no' | 'task_prompt' | 'created_at' | 'forked_from_job_id'
>;

/** The rows a fork copied, oldest first. */
export function copiedRows<T extends ThreadRow>(rows: readonly T[]): T[] {
  return rows
    .filter((row) => Boolean(row.forked_from_job_id))
    .sort((left, right) => left.turn_no - right.turn_no);
}

/**
 * The turn a fork was made from, in the task it came from, or undefined for a
 * task that is not a fork. The membership names it; without one, the newest
 * copied row does.
 */
export function forkAnchorOf(
  job: Pick<AgentJob, 'forkSourceJobId'>,
  copied: readonly ThreadRow[],
): string | undefined {
  return job.forkSourceJobId ?? copied.at(-1)?.forked_from_job_id ?? undefined;
}

/**
 * The events a task's thread holds for the turns a fork inherited from it:
 * its own turns up to `through`. Its copied turns have no events.
 */
export function inheritedEvents(
  events: readonly AgentThreadEventApi[],
  through: number,
): AgentThreadEventApi[] {
  return events.filter((event) => event.turn_no <= through);
}

/**
 * The prompts of the inherited turns, each named by the turn that ran it: the
 * job its events name, or else the row the fork copied.
 */
export function inheritedContext(
  copied: readonly ThreadRow[],
  events: readonly AgentThreadEventApi[],
): TurnContext {
  const ranBy = new Map(events.map((event) => [event.turn_no, event.job_id]));
  return {
    // Every inherited turn has ended: it is a copy of a turn that had.
    isAttemptActive: () => false,
    inputs: copied.flatMap((row) => {
      if (typeof row.task_prompt !== 'string') return [];
      const jobId = ranBy.get(row.turn_no) ?? row.forked_from_job_id ?? row.id;
      return [{ jobId, turnNo: row.turn_no, text: row.task_prompt, at: row.created_at ?? null }];
    }),
  };
}

/**
 * The fork's trajectory: the inherited steps, then its own. The copied rows'
 * own steps are only their prompts, which the inherited steps already hold.
 */
export function withInheritedSteps(
  own: readonly TrajectoryStep[],
  inherited: readonly TrajectoryStep[],
  copiedJobIds: ReadonlySet<string>,
): TrajectoryStep[] {
  return [...inherited, ...own.filter((step) => !copiedJobIds.has(step.jobId))];
}
