import type { Span } from '@/lib/trajectory/spans';
import type { ApiSchemas } from '../generated';
import { jsonRequest, requestJson, withQuery } from '../request';
import type { Sent } from '../sent';

/** The control plane's bound for one request. */
export const AGENT_TRAJECTORY_TIMING_BATCH_SIZE = 100;

/** `partial`: a measured lower bound. `unavailable`: no number at all. */
export type ResourceMetricStatus = ApiSchemas['ResourceMetricBrief']['status'];

/**
 * Each code maps to one fixed sentence, so that no UID, lease token, kernel field or exception text
 * can reach a page.
 */
export type TurnResourceReasonCode = NonNullable<
  ApiSchemas['ResourceMetricBrief']['reason_codes']
>[number];

/** What a summary records; `interrupted` is derived from an attempt that ended while collecting. */
export type TurnResourceState = 'collecting' | 'final';

/** On the guest's monotonic clock. */
export type TurnResourceWindowApi = Sent<ApiSchemas['TurnResourceWindow']>;

/** Scheduler time: with several cores `usec` may exceed the wall-clock duration. */
export type TurnCpuResourcesApi = Sent<ApiSchemas['TurnCpuResources']>;

/**
 * Sampled peak of proportional resident memory (PSS); it leaves out the VM kernel, unmapped page
 * cache and host services.
 */
export type TurnMemoryResourcesApi = Sent<ApiSchemas['TurnMemoryResources']>;

/** I/O charged to the member's own tasks, not what the host disk did. */
export type TurnStorageIoResourcesApi = Sent<ApiSchemas['TurnStorageIoResources']>;

/** Derived: a `collecting` snapshot of an attempt that has ended reads as `interrupted`. */
export type TurnResourceSummaryApi = Sent<ApiSchemas['TurnResourceSummary']>;

export type ResourceMetricBriefApi = Sent<ApiSchemas['ResourceMetricBrief']>;

/**
 * `source_mismatch`: the run's attempts were measured by different capabilities, which are never
 * summed.
 */
export type RunResourceSummaryApi = Sent<ApiSchemas['RunResourceSummary']>;

export type AgentAttemptSummaryApi = Sent<ApiSchemas['AgentAttemptSummary']>;

export type AgentTrajectoryAttemptTimingApi = Sent<ApiSchemas['AgentTrajectoryAttemptTiming']>;

export type AgentTrajectoryJobTimingApi = Sent<ApiSchemas['AgentTrajectoryJobTiming']>;

export type AgentTrajectoryTimingResponseApi = Sent<ApiSchemas['AgentTrajectoryTimingResponse']>;

export type AgentAttemptTrajectoryApi = Omit<
  Sent<ApiSchemas['AgentAttemptTrajectory']>,
  'spans'
> & { spans: Span[] };

export async function getAgentTrajectoryTimings(
  jobIds: string[],
  signal?: AbortSignal,
): Promise<AgentTrajectoryTimingResponseApi> {
  return requestJson(
    '/v1/agent/jobs/trajectory-telemetry',
    jsonRequest('POST', { job_ids: jobIds }, signal),
  );
}

/** The attempt with its spans of `kinds`, in the order they were opened. */
export async function getAgentAttemptTrajectory(
  jobId: string,
  attemptId: number,
  kinds: Span['kind'][],
  signal?: AbortSignal,
): Promise<AgentAttemptTrajectoryApi> {
  const path = `/v1/agent/jobs/${encodeURIComponent(jobId)}/attempts/${attemptId}/trajectory`;
  return requestJson(withQuery(path, { kind: kinds }), { signal });
}
