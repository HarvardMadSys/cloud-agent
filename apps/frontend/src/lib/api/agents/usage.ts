import type { ApiSchemas } from '../generated';
import { getJsonOrNull } from '../request';
import type { Sent } from '../sent';

export type AgentUsageStatus = keyof NonNullable<
  ApiSchemas['AdminUsageAggregate']['status_counts']
>;

/** A metric nothing reported is null, never zero. `reasoning` is part of `tokens_out`. */
export type AgentUsageTotalsApi = ApiSchemas['UsageSums'];

/**
 * Across the job's retries; a counter that no call reported is null. `reasoning_tokens` is part of
 * `output_tokens` (Codex only); `normalized_input_tokens` is cache-inclusive, null when the agent's
 * counters cannot establish it. `source` null reads as `personal`, the owner's own connection.
 */
export type AgentJobUsageApi = Sent<ApiSchemas['JobUsageResponse']>;

/** Null when the job is not the caller's. */
export async function getAgentJobUsage(
  jobId: string,
  signal?: AbortSignal,
): Promise<AgentJobUsageApi | null> {
  return getJsonOrNull(`/v1/agent/jobs/${encodeURIComponent(jobId)}/usage`, signal);
}
