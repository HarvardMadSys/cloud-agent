// Each turn's attempts and how long each ran, with the tool time inside it, as `POST
// /v1/agent/jobs/trajectory-telemetry` reports them.

import { useEffect, useMemo, useRef, useState } from 'react';

import {
  AGENT_TRAJECTORY_TIMING_BATCH_SIZE,
  getAgentTrajectoryTimings,
  type AgentJobApi,
  type AgentTrajectoryAttemptTimingApi,
  type AgentTrajectoryJobTimingApi,
} from '@/lib/api/agents';
import { finiteMetric, formatDuration } from '@/lib/metricFormat';
import { onceRested } from '../taskOpening';

const LOAD_CONCURRENCY = 4;

export interface AttemptTiming {
  key: string;
  turnNo: number;
  attemptNo: number | null;
  /** When a host claimed the turn for it: absent while it may still be read, null if not said. */
  startedAt?: string | null;
  durationMs: number | null;
  toolsMs: number | null;
  otherMs: number | null;
  approximate: boolean;
}

type TimingField = 'durationMs' | 'toolsMs' | 'otherMs';

/** What is known of an attempt: all of it from the timing read, less from the turn's row. */
type KnownTiming = Partial<AgentTrajectoryAttemptTimingApi> & { attempt_id: number };

async function mapWithConcurrency<Item, Result>(
  items: Item[],
  limit: number,
  fn: (item: Item, index: number) => Promise<Result>,
): Promise<Result[]> {
  const results = new Array<Result>(items.length);
  let next = 0;
  async function worker() {
    while (next < items.length) {
      const index = next++;
      results[index] = await fn(items[index], index);
    }
  }
  await Promise.all(
    Array.from({ length: Math.min(limit, items.length) }, async () => {
      await worker();
    }),
  );
  return results;
}

function timingCacheKey(job: AgentJobApi): string {
  return `${job.id}:${job.revision}:${job.current_attempt_id}`;
}

function chunksOf<T>(items: T[], size: number): T[][] {
  const chunks: T[][] = [];
  for (let index = 0; index < items.length; index += size) {
    chunks.push(items.slice(index, index + size));
  }
  return chunks;
}

function validTimingBatch(
  requested: AgentJobApi[],
  returned: AgentTrajectoryJobTimingApi[],
): boolean {
  return (
    requested.length === returned.length &&
    returned.every((timing, index) => timing.job_id === requested[index].id)
  );
}

/**
 * `trajectory` is null until the read for these jobs has ended, and leaves out the turns it failed
 * for. Until then, a turn whose row names no attempt, as an earlier turn's does, keeps the attempts
 * last `shown`.
 */
function attemptTimings(
  jobs: AgentJobApi[],
  trajectory: Map<string, AgentTrajectoryJobTimingApi> | null,
  shown: AttemptTiming[],
): AttemptTiming[] {
  return jobs.flatMap((job) => {
    const selected = job.telemetry_attempt_id;
    if (!trajectory && selected == null) {
      const kept = shown.filter((attempt) => attempt.key.startsWith(`${job.id}:`));
      if (kept.length > 0) return kept;
    }
    const read = trajectory?.get(job.id)?.attempts;
    const attempts: KnownTiming[] = [...(read ?? job.attempt_telemetry ?? [])];
    if (!read && selected != null && !attempts.some(({ attempt_id }) => attempt_id === selected)) {
      attempts.push({ attempt_id: selected, duration_ms: job.duration_ms });
    }
    if (attempts.length === 0 && job.state !== 'queued') {
      // A turn whose timing read failed must not disappear from coverage.
      attempts.push({ attempt_id: 0 });
    }
    return attempts.map((attempt) => {
      const durationMs = finiteMetric(attempt.duration_ms);
      // What a running attempt has so far is soon out of date, so it has none until it ends.
      const toolsMs = durationMs === null ? null : finiteMetric(attempt.tool_time_ms);
      return {
        key: `${job.id}:${attempt.attempt_id}`,
        turnNo: job.turn_no,
        attemptNo: attempt.attempt_no ?? null,
        startedAt: attempt.started_at ?? (trajectory ? null : undefined),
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
 * says whether the sum is short of the whole.
 */
export function attemptTotal(attempts: AttemptTiming[], field: TimingField): string {
  const values = attempts.flatMap((attempt) => (attempt[field] === null ? [] : [attempt[field]]));
  if (values.length === 0 || (field === 'otherMs' && values.length !== attempts.length)) return '—';
  return formatDuration(values.reduce((sum, value) => sum + value, 0)) ?? '—';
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
export function attemptSum(
  attempts: AttemptTiming[],
  field: 'durationMs' | 'toolsMs' | 'otherMs',
): number | null {
  let sum = 0;
  for (const attempt of attempts) {
    const value = attempt[field];
    if (value === null) return null;
    sum += value;
  }
  return attempts.length > 0 ? sum : null;
}

/**
 * The conversation's attempts with their timing, read in batches and kept per turn revision. A
 * failed read keeps the timing the turn rows already carry.
 */
export function useAttemptTimings(jobs: AgentJobApi[]): AttemptTiming[] {
  const trajectoryCache = useRef(new Map<string, AgentTrajectoryJobTimingApi>());
  const [loaded, setLoaded] = useState<{
    source: AgentJobApi[];
    trajectory: Map<string, AgentTrajectoryJobTimingApi>;
  } | null>(null);

  useEffect(() => {
    if (jobs.length === 0) return;
    const controller = new AbortController();
    async function load() {
      const trajectory = new Map<string, AgentTrajectoryJobTimingApi>();
      const uncached: AgentJobApi[] = [];
      for (const job of jobs) {
        if (job.state === 'queued' && job.current_attempt_id === null) {
          trajectory.set(job.id, { job_id: job.id, attempts: [] });
          continue;
        }
        const cached = trajectoryCache.current.get(timingCacheKey(job));
        if (cached) trajectory.set(job.id, cached);
        else uncached.push(job);
      }

      const batches = chunksOf(uncached, AGENT_TRAJECTORY_TIMING_BATCH_SIZE);
      const batchResults = await mapWithConcurrency(batches, LOAD_CONCURRENCY, async (batch) => {
        try {
          const response = await getAgentTrajectoryTimings(
            batch.map((job) => job.id),
            controller.signal,
          );
          if (!validTimingBatch(batch, response.jobs)) {
            throw new Error('Invalid trajectory timing response');
          }
          return { batch, response };
        } catch {
          return { batch, response: null };
        }
      });
      if (controller.signal.aborted) return;

      for (const result of batchResults) {
        if (!result.response) continue;
        result.response.jobs.forEach((timing, index) => {
          const job = result.batch[index];
          trajectoryCache.current.set(timingCacheKey(job), timing);
          trajectory.set(job.id, timing);
        });
      }
      setLoaded({ source: jobs, trajectory });
    }
    const cancel = onceRested(() => void load());
    return () => {
      cancel();
      controller.abort();
    };
  }, [jobs]);

  const shown = useRef<AttemptTiming[]>([]);
  const attempts = useMemo(
    () => attemptTimings(jobs, loaded?.source === jobs ? loaded.trajectory : null, shown.current),
    [jobs, loaded],
  );
  useEffect(() => {
    shown.current = attempts;
  }, [attempts]);
  return attempts;
}
