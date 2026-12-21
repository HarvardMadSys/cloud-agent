// One run's input tokens, as every screen counts them: cache reads and cache
// writes included (`normalized_input_tokens`, which the server derives from
// each agent's own counters). An agent whose counters cannot say whether its
// input includes the cache has no such count; its own count is kept apart and
// shown under its own name, never as input tokens.

import type { AgentJobUsageApi } from '@/lib/api/agents';

export interface ReportedInput {
  tokens: number;
  /** Whether `tokens` includes cache reads and cache writes. */
  withCache: boolean;
}

function counted(value: number | null | undefined): value is number {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0;
}

export function reportedInput(
  runtime: AgentJobUsageApi['runtime'] | null | undefined,
): ReportedInput | null {
  if (counted(runtime?.normalized_input_tokens)) {
    return { tokens: runtime.normalized_input_tokens, withCache: true };
  }
  if (counted(runtime?.input_tokens)) return { tokens: runtime.input_tokens, withCache: false };
  return null;
}
