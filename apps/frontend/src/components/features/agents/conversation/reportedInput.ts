// One run's input tokens with cache reads and writes included (`normalized_input_tokens`). An
// agent whose counters cannot say whether they include the cache has its own count shown under its
// own name, never as input tokens.

import type { AgentJobUsageApi } from '@/lib/api/agents';

interface ReportedInput {
  tokens: number;
  /** Whether `tokens` includes cache reads and cache writes. */
  withCache: boolean;
}

export function counted(value: number | null | undefined): value is number {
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
