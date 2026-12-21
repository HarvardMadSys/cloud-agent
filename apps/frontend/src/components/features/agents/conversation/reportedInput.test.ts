import { describe, expect, it } from 'vitest';

import type { AgentJobUsageApi } from '@/lib/api/agents';
import { reportedInput } from './reportedInput';

function runtime(overrides: Partial<AgentJobUsageApi['runtime']>): AgentJobUsageApi['runtime'] {
  return {
    source: 'runtime',
    input_tokens: null,
    output_tokens: null,
    cache_read_tokens: null,
    ...overrides,
  };
}

describe('reportedInput', () => {
  it('counts input with the cache, whatever the agent’s own counter left out', () => {
    // Claude Code counts uncached input apart from cache reads; the server sums them.
    expect(
      reportedInput(
        runtime({
          input_tokens: 36_100,
          cache_read_tokens: 332_800,
          normalized_input_tokens: 368_900,
        }),
      ),
    ).toEqual({ tokens: 368_900, withCache: true });
  });

  it('keeps an agent’s own count apart when nothing says whether it includes the cache', () => {
    expect(reportedInput(runtime({ input_tokens: 1000 }))).toEqual({
      tokens: 1000,
      withCache: false,
    });
    expect(reportedInput(runtime({ input_tokens: 1000, normalized_input_tokens: null }))).toEqual({
      tokens: 1000,
      withCache: false,
    });
  });

  it('has no input when nothing was reported', () => {
    expect(reportedInput(runtime({}))).toBeNull();
    expect(reportedInput(null)).toBeNull();
  });
});
