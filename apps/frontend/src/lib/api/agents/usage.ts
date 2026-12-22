import { getJsonOrNull } from '../request';

export type AgentUsageStatus = 'pending' | 'available' | 'partial' | 'unavailable';

/** A metric nothing reported is null, never zero. `reasoning` is part of `tokens_out`. */
export interface AgentUsageTotalsApi {
  calls: number | null;
  tokens_in: number | null;
  tokens_out: number | null;
  cache_read: number | null;
  cache_write: number | null;
  reasoning: number | null;
  spent_usd: string | null;
}

/** Across the job's retries; a counter that no call reported is null. */
export interface AgentJobUsageApi {
  runtime: {
    source: 'runtime';
    input_tokens: number | null;
    output_tokens: number | null;
    cache_read_tokens: number | null;
    cache_write_tokens?: number | null;
    /** Of `output_tokens` (Codex only). */
    reasoning_tokens?: number | null;
    /** Cache-inclusive; null when the agent's counters cannot establish it. */
    normalized_input_tokens?: number | null;
  };
  /** Ran on a model connection, not on anything this service meters by cost. */
  external_provider?: boolean;
  /**
   * `personal`: the owner's own connection, also what null reads as. `provided`: the deployment's.
   */
  source?: 'personal' | 'provided' | null;
  /** Opaque; of two reads, the one with the greater version saw everything the other did. */
  version?: string | null;
}

/** Null when the job is not the caller's. */
export async function getAgentJobUsage(
  jobId: string,
  signal?: AbortSignal,
): Promise<AgentJobUsageApi | null> {
  return getJsonOrNull(`/v1/agent/jobs/${encodeURIComponent(jobId)}/usage`, signal);
}
