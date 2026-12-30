// The number on a message sent into a running turn: the agent's step it arrived during.

import type { AttemptLog, Trajectory } from '@/lib/api/agents/spans';
import { isOver } from '@/lib/trajectory/trajectory';
import { runOutcomeOf } from './runOutcome';
import type { StepTurn } from './trajectorySteps';
import { stepsOfTurn } from './turnSteps';

interface Read {
  attempts: readonly AttemptLog[];
  row: StepTurn | undefined;
  /** What the number was made of. */
  parts: readonly unknown[];
  step: number | null;
}

/** The attempt up to the message, with what the answers begun by then have written since. */
function until(attempt: AttemptLog, message: number): AttemptLog {
  const end = attempt.spans.findIndex(({ no }) => no === message);
  const before = attempt.spans.slice(0, end + 1);
  const answers = new Set(before.flatMap(({ kind, no }) => (kind === 'answer' ? no : [])));
  const written = attempt.spans.slice(end + 1).filter(({ parent }) => answers.has(parent));
  return { ...attempt, spans: [...before, ...written] };
}

const sameParts = (a: readonly unknown[], b: readonly unknown[]) =>
  a.length === b.length && a.every((part, index) => part === b[index]);

/**
 * Reads the number for each record of a running turn, and numbers the steps again only when it can
 * change: while the answer that the message came into is being written, since it counts only if it
 * says something, and when an earlier attempt or the prompt of the turn is read after the message.
 */
export function createSteerReader() {
  const reads = new Map<string, Read>();
  return (trajectory: Trajectory, rows: readonly StepTurn[], spanId: string) => {
    // The parts of `spanIdOf`.
    const [attemptId, message] = spanId.split(':').map(Number);
    const isIts = (attempt: AttemptLog) => attempt.attempt_id === attemptId;
    const attempts = [...trajectory.values()].find((ofTurn) => ofTurn.some(isIts));
    if (!attempts) return null;
    const at = attempts.findIndex(isIts);
    const { job_id: jobId, turn_no: turnNo } = attempts[at];
    const row = rows.find(({ id }) => id === jobId);
    const known = reads.get(spanId);
    if (known?.attempts === attempts && known.row === row) return known.step;

    const attempt = until(attempts[at], message);
    const earlier = attempts.slice(0, at);
    const outcome = row && [runOutcomeOf(row), row.current_attempt_id];
    const parts = [...earlier, isOver(attempt), ...(outcome ?? []), ...attempt.spans];
    let step = known?.step ?? null;
    if (!known || !sameParts(known.parts, parts)) {
      const steps = stepsOfTurn({ jobId, turnNo, attempts: [...earlier, attempt], row });
      step = steps.find(({ key }) => key === spanId)?.steer?.duringStep ?? null;
    }
    reads.set(spanId, { attempts, row, parts, step });
    return step;
  };
}
