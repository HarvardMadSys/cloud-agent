import { readTrajectory, type AgentJobApi } from '@/lib/api/agents';
import type { AgentReadScope } from '@/lib/api/agentReadScope';
import type { AttemptLog } from '@/lib/trajectory/spans';
import { attemptsOf, isOver, type Trajectory } from '@/lib/trajectory/trajectory';

type Draw = (attempts: readonly AttemptLog[]) => void;

export interface StepsRead {
  /** Done with the newest steps, or without them. */
  begun: Promise<unknown>;
  all: Promise<readonly AttemptLog[]>;
  /** From now on each page is drawn as it comes. Those that are here are drawn at once. */
  drawWith: (draw: Draw) => void;
}

/** Begins to read what was done in a conversation in attempts after `after`. */
export function readSteps(
  reads: Pick<AgentReadScope, 'readTrajectoryPage'>,
  jobId: string,
  { after, signal }: { after: number; signal: AbortSignal },
): StepsRead {
  const here: AttemptLog[] = [];
  let draw: Draw = (attempts) => here.push(...attempts);
  const first = reads.readTrajectoryPage(jobId, { after, signal });
  const all = readTrajectory(jobId, {
    after,
    first,
    signal,
    onRead: (attempts) => draw(attempts),
  }).then((attempts) => attempts ?? []);
  // Its failure is told to whoever waits for it.
  all.catch(() => undefined);
  return {
    begun: first.catch(() => undefined),
    all,
    drawWith: (next) => {
      draw = next;
      if (here.length > 0) next(here);
    },
  };
}

/**
 * Whether the trajectory, read beside the turn's row, has all that the row tells of. What is
 * missing of a running turn comes over its stream. An attempt that is over has all of its log.
 */
export function hasAllOf(
  trajectory: Trajectory,
  {
    id,
    state,
    current_attempt_id: current,
  }: Pick<AgentJobApi, 'id' | 'state' | 'current_attempt_id'>,
): boolean {
  // The turn before it may be running still.
  if (state === 'queued') return true;
  const running = state === 'running' ? current : null;
  const isKnown = current === running || attemptsOf(trajectory, id).some(isAttempt(current));
  return (
    isKnown &&
    [...trajectory.values()].flat().every((one) => isOver(one) || isAttempt(running)(one))
  );
}

const isAttempt = (id: number | null) => (attempt: AttemptLog) => attempt.attempt_id === id;

/**
 * The turns, by number, whose steps are still being read: those after `after`, up to `through`. The
 * newest are read first.
 */
export interface UnreadTurns {
  after: number;
  through: number;
}

export const ALL_UNREAD: UnreadTurns = { after: 0, through: Infinity };

export function isUnread(turns: UnreadTurns | null, turnNo: number): boolean {
  return turns !== null && turnNo > turns.after && turnNo <= turns.through;
}

/** What is left to read once `attempts` are here, of which the last may be incomplete. */
export function withoutRead(turns: UnreadTurns, attempts: readonly AttemptLog[]): UnreadTurns {
  const oldest = attempts.at(-1);
  return oldest ? { ...turns, through: oldest.turn_no } : turns;
}
