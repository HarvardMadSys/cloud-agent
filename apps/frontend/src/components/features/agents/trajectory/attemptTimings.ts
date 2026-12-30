// Each turn's attempts and how long each ran, with the tool time inside it.

import type { AgentJobApi } from '@/lib/api/agents';
import { finiteMetric, formatDuration } from '@/lib/metricFormat';
import type { AttemptHead, Trajectory } from '@/lib/api/agents/spans';
import { attemptsOf } from '@/lib/trajectory/trajectory';

export interface AttemptTiming {
  key: string;
  turnNo: number;
  attemptNo: number | null;
  durationMs: number | null;
  toolsMs: number | null;
  otherMs: number | null;
  approximate: boolean;
}

type TimingField = 'durationMs' | 'toolsMs' | 'otherMs';

/** What is known of an attempt: all of it once its log was read, less from the turn's row. */
type KnownTiming = Partial<AttemptHead> & { attempt_id: number };

function rowTimings(job: AgentJobApi): KnownTiming[] {
  const attempt = job.telemetry_attempt_id;
  if (attempt != null) return [{ attempt_id: attempt, duration_ms: job.duration_ms }];
  // A turn whose attempts were not read must not disappear from the sums' coverage.
  return job.state === 'queued' ? [] : [{ attempt_id: 0 }];
}

/** The attempts of the turns `jobs`, with their timing. */
export function attemptTimings(jobs: AgentJobApi[], trajectory: Trajectory): AttemptTiming[] {
  return jobs.flatMap((job) => {
    const read: readonly KnownTiming[] = attemptsOf(trajectory, job.id);
    return (read.length > 0 ? read : rowTimings(job)).map((attempt) => {
      const durationMs = finiteMetric(attempt.duration_ms);
      // What a running attempt has so far is soon out of date, so it has none until it ends.
      const toolsMs = durationMs === null ? null : finiteMetric(attempt.tool_time_ms);
      return {
        key: `${job.id}:${attempt.attempt_id}`,
        turnNo: job.turn_no,
        attemptNo: attempt.attempt_no ?? null,
        durationMs,
        toolsMs,
        approximate: Boolean(toolsMs) && !attempt.tool_timing_exact,
        // Conflicting measurements cannot prove a remainder.
        otherMs:
          durationMs !== null && toolsMs !== null && toolsMs <= durationMs
            ? durationMs - toolsMs
            : null,
      };
    });
  });
}

/**
 * One column of the attempts' timing summed, and a dash when none has a value. `leavesOutRuns`
 * says whether the sum is short of the whole. `say` writes it, `wholeDuration` where it is
 * said to the second.
 */
export function attemptTotal(
  attempts: AttemptTiming[],
  field: TimingField,
  say = formatDuration,
): string {
  const values = attempts.flatMap((attempt) => (attempt[field] === null ? [] : [attempt[field]]));
  if (values.length === 0 || (field === 'otherMs' && values.length !== attempts.length)) return '—';
  return say(values.reduce((sum, value) => sum + value, 0)) ?? '—';
}

/**
 * Whether a column's sum leaves something out: some attempt has no value, or the attempts are
 * `partial` (they leave out turns the page has not loaded).
 */
export function leavesOutRuns(
  attempts: AttemptTiming[],
  field: TimingField,
  partial: boolean,
): boolean {
  return partial || attempts.some((attempt) => attempt[field] === null);
}

/**
 * One column summed in ms: null unless every attempt has a value, so a part is never drawn against
 * a whole it does not belong to.
 */
export function attemptSum(attempts: AttemptTiming[], field: TimingField): number | null {
  let sum = 0;
  for (const attempt of attempts) {
    const value = attempt[field];
    if (value === null) return null;
    sum += value;
  }
  return attempts.length > 0 ? sum : null;
}
