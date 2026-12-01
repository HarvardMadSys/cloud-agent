import { useEffect, useMemo, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import {
  AGENT_TRAJECTORY_TIMING_BATCH_SIZE,
  getAgentTrajectoryTimings,
  type AgentJobApi,
  type AgentTrajectoryAttemptTimingApi,
  type AgentTrajectoryJobTimingApi,
  type AttemptResourcesApi,
} from '@/lib/api/agents';
import { formatDuration } from '../conversation/TurnFooter';

const LOAD_CONCURRENCY = 4;

interface AttemptTiming {
  key: string;
  turnNo: number;
  attemptNo: number | null;
  durationMs: number | null;
  toolsMs: number | null;
  otherMs: number | null;
  approximate: boolean;
}

function measured(value: number | null | undefined): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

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
  return `${job.id}:${job.revision ?? job.state}:${job.current_attempt_id}`;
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

function toolTiming(
  compact: AgentTrajectoryAttemptTimingApi | undefined,
  resources: AttemptResourcesApi | null | undefined,
): Pick<AttemptTiming, 'toolsMs' | 'approximate'> {
  if (compact) {
    const toolsMs = compact.tool_calls_truncated ? null : measured(compact.tool_time_ms);
    return {
      toolsMs,
      approximate: toolsMs !== null && toolsMs > 0 && !compact.tool_timing_exact,
    };
  }
  const toolsMs = resources?.tool_calls_truncated ? null : measured(resources?.tool_time_ms);
  const exact = Boolean(
    resources?.tool_calls?.length &&
    resources.tool_calls.every((call) => call.timing_source === 'exact'),
  );
  return { toolsMs, approximate: toolsMs !== null && toolsMs > 0 && !exact };
}

/** Resource totals belong only to the attempt explicitly named by the job. */
function attemptTimings(
  jobs: AgentJobApi[],
  trajectory: Map<string, AgentTrajectoryJobTimingApi>,
): AttemptTiming[] {
  return jobs.flatMap((job) => {
    const compact = trajectory.get(job.id);
    const attempts: Array<{
      attempt_id: number;
      attempt_no: number | null;
      duration_ms: number | null;
    }> = [...(compact?.attempts ?? job.attempt_telemetry ?? [])];
    const selected = job.telemetry_attempt_id;
    if (
      compact === undefined &&
      selected != null &&
      !attempts.some((attempt) => attempt.attempt_id === selected)
    ) {
      attempts.push({
        attempt_id: selected,
        attempt_no: null,
        duration_ms: job.duration_ms ?? null,
      });
    }
    if (attempts.length === 0 && job.state !== 'queued') {
      // A turn whose timing read failed must not disappear from coverage.
      attempts.push({ attempt_id: 0, attempt_no: null, duration_ms: null });
    }
    return attempts.map((attempt) => {
      const compactAttempt = compact?.attempts.find(
        (candidate) => candidate.attempt_id === attempt.attempt_id,
      );
      const resources = attempt.attempt_id === selected ? job.resources : null;
      const durationMs = measured(attempt.duration_ms);
      const { toolsMs, approximate } = toolTiming(compactAttempt, resources);
      return {
        key: `${job.id}:${attempt.attempt_id}`,
        turnNo: job.turn_no ?? 1,
        attemptNo: attempt.attempt_no,
        durationMs,
        toolsMs,
        approximate,
        // Conflicting measurements cannot prove a remainder.
        otherMs:
          durationMs !== null && toolsMs !== null && toolsMs <= durationMs
            ? durationMs - toolsMs
            : null,
      };
    });
  });
}

function total(attempts: AttemptTiming[], field: 'durationMs' | 'toolsMs' | 'otherMs'): string {
  const values = attempts.flatMap((attempt) => (attempt[field] === null ? [] : [attempt[field]]));
  if (values.length === 0 || (field === 'otherMs' && values.length !== attempts.length)) return '—';
  const duration = formatDuration(values.reduce((sum, value) => sum + value, 0));
  const approximate =
    field !== 'durationMs' &&
    attempts.some((attempt) => attempt[field] !== null && attempt.approximate);
  return `${values.length === attempts.length ? '' : '≥ '}${approximate ? '≈ ' : ''}${duration}`;
}

export function TrajectoryTimeBreakdown({ jobs }: { jobs: AgentJobApi[] }) {
  const t = useT();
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
          // A failed batch keeps the timing its turns already carry.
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
    void load();
    return () => controller.abort();
  }, [jobs]);

  const attempts = useMemo(
    () => attemptTimings(jobs, loaded?.source === jobs ? loaded.trajectory : new Map()),
    [jobs, loaded],
  );
  const complete = attempts.filter((attempt) => attempt.otherMs !== null).length;
  const approximate = attempts.some((attempt) => attempt.approximate);

  return (
    <section
      aria-label={t('trajectory.time.title')}
      className="border-t border-gray-100 px-4 py-3 dark:border-white/5"
    >
      <h3 className="text-[11px] font-medium text-gray-600 dark:text-gray-300">
        {t('trajectory.time.title')}
      </h3>
      {attempts.length === 0 ? (
        <p className="mt-1 text-[11px] text-gray-400 dark:text-gray-500">
          {t('trajectory.time.none')}
        </p>
      ) : (
        <>
          <dl className="mt-2 grid grid-cols-3 gap-3 text-[11px]">
            {[
              {
                label: t('trajectory.time.execution'),
                value: total(attempts, 'durationMs'),
                tone: '',
              },
              {
                label: t('trajectory.time.tools'),
                value: total(attempts, 'toolsMs'),
                tone: 'text-amber-600 dark:text-amber-400',
              },
              {
                label: t('trajectory.time.other'),
                value: total(attempts, 'otherMs'),
                tone: 'text-violet-600 dark:text-violet-400',
              },
            ].map(({ label, value, tone }) => (
              <div key={label}>
                <dt className="text-gray-500 dark:text-gray-400">{label}</dt>
                <dd
                  className={`mt-0.5 text-[13px] font-medium tabular-nums ${tone || 'text-gray-800 dark:text-gray-200'}`}
                >
                  {value}
                </dd>
              </div>
            ))}
          </dl>
          <p className="mt-2 text-[10px] leading-relaxed text-gray-400 dark:text-gray-500">
            {t('trajectory.time.note')}
            {approximate ? ` ${t('trajectory.time.approximate')}` : ''}
            {complete < attempts.length ? ` ${t('trajectory.time.partial')}` : ''}
          </p>
          {attempts.length > 1 ? (
            <details className="mt-2 text-[11px] text-gray-500 dark:text-gray-400">
              <summary className="cursor-pointer">
                {t('trajectory.time.byAttempt', { count: attempts.length })}
              </summary>
              <div className="mt-2 max-h-40 overflow-auto">
                <table className="w-full whitespace-nowrap text-left tabular-nums">
                  <thead>
                    <tr>
                      <th scope="col" className="pb-1 font-medium">
                        {t('trajectory.time.turnAttempt')}
                      </th>
                      <th scope="col" className="pb-1 pr-3 text-right font-medium">
                        {t('trajectory.time.executionColumn')}
                      </th>
                      <th scope="col" className="pb-1 pr-3 text-right font-medium">
                        {t('trajectory.lane.tools')}
                      </th>
                      <th scope="col" className="pb-1 text-right font-medium">
                        {t('trajectory.lane.other')}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {attempts.map((attempt) => (
                      <tr key={attempt.key}>
                        <th scope="row" className="py-0.5 font-normal">
                          {attempt.turnNo} / {attempt.attemptNo ?? '—'}
                        </th>
                        <td className="pr-3 text-right">
                          {formatDuration(attempt.durationMs) ?? '—'}
                        </td>
                        <td className="pr-3 text-right">
                          {attempt.approximate ? '≈ ' : ''}
                          {formatDuration(attempt.toolsMs) ?? '—'}
                        </td>
                        <td className="text-right">
                          {attempt.approximate && attempt.otherMs !== null ? '≈ ' : ''}
                          {formatDuration(attempt.otherMs) ?? '—'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          ) : null}
        </>
      )}
    </section>
  );
}
