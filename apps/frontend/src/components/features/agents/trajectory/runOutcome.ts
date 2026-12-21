// How a run ended, for the step its records end with.
//
// When an attempt had failed tool calls, the host ends it with a count of them
// (`turn_stream.py`), stored as an `error` record: "2 tool calls failed". The
// host writes it when the agent's CLI has finished and before the turn is
// settled, and the count is not why a turn fails: each call already shows that
// it failed, and a run often recovers from them. The Trajectory shows the
// record as the run's outcome instead, read from the turn's row, which is what
// Run details shows. Only a run that failed is drawn as a failure.

import type { Translator } from '@/lib/i18n/translate';
import type { StepStatus } from './trajectorySteps';
import type { StepLabel } from './trajectoryStepText';

/** How a turn ended, from its row: a stop the owner asked for is told apart. */
export type RunOutcome = 'completed' | 'failed' | 'stopped' | 'cancelled';

/** What the step that ends an attempt says: how the run ended, and how many calls failed. */
export interface StepOutcome {
  /** Null while the turn's row does not say, as for an earlier attempt or a run still settling. */
  outcome: RunOutcome | null;
  toolErrors: number;
}

/**
 * The host's count of failed calls: "1 tool call failed", "2 tool calls
 * failed", or "N tool call(s) failed" in runs recorded before the host counted
 * in real plurals.
 */
const TOOL_ERROR_COUNT = /^(\d+) tool call(?:s|\(s\))? failed$/;

/** The number of failed calls an error record counts, or null for any other error. */
export function toolErrorCount(text: string): number | null {
  const match = TOOL_ERROR_COUNT.exec(text);
  return match ? Number(match[1]) : null;
}

const OUTCOME_BY_STATE: Record<string, RunOutcome> = {
  succeeded: 'completed',
  failed: 'failed',
  cancelled: 'cancelled',
};

/** How the turn whose row is `job` ended, or null while it has not. */
export function runOutcomeOf(job: {
  state: string;
  cancel_requested?: boolean;
}): RunOutcome | null {
  // Own entries only: a state named after an Object.prototype member is no outcome.
  const outcome = Object.hasOwn(OUTCOME_BY_STATE, job.state) ? OUTCOME_BY_STATE[job.state] : null;
  return outcome === 'cancelled' && job.cancel_requested === true ? 'stopped' : outcome;
}

/** The name of the step that ends an attempt, by how its run ended. */
export const OUTCOME_LABEL: Record<RunOutcome, StepLabel> = {
  completed: 'runCompleted',
  failed: 'runFailed',
  stopped: 'runStopped',
  cancelled: 'runCancelled',
};

/** The status of the step that ends an attempt: a stop is a cancellation, never a failure. */
export const OUTCOME_STATUS: Record<RunOutcome, StepStatus> = {
  completed: 'completed',
  failed: 'failed',
  stopped: 'cancelled',
  cancelled: 'cancelled',
};

/** The count beside the outcome: calls a completed run recovered from, or calls that failed. */
export function outcomeDetail(t: Translator, { outcome, toolErrors }: StepOutcome): string {
  const one = toolErrors === 1;
  if (outcome === 'completed') {
    return t(one ? 'trajectory.outcome.recovered.one' : 'trajectory.outcome.recovered.other', {
      count: toolErrors,
    });
  }
  return t(one ? 'trajectory.outcome.failedCalls.one' : 'trajectory.outcome.failedCalls.other', {
    count: toolErrors,
  });
}
