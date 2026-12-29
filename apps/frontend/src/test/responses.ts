// Response bodies as the API sends them, with every field: what a test leaves out was not reported.

import type { AgentJobUsageApi, AgentThreadStatsApi } from '@/lib/api/agents';
import type { AgentMemory, AgentMemoryScope } from '@/lib/api/agentMemory';
import type { AgentQuestionRequestApi } from '@/lib/api/questions';

type AgentQuestionApi = AgentQuestionRequestApi['questions'][number];

/** A turn's usage read; a counter the test does not name is null. */
export function jobUsage(
  runtime: Partial<AgentJobUsageApi['runtime']> = {},
  fields: Partial<Omit<AgentJobUsageApi, 'runtime'>> = {},
): AgentJobUsageApi {
  return { runtime: runtimeUsage(runtime), source: null, version: null, ...fields };
}

export function runtimeUsage(
  counters: Partial<AgentJobUsageApi['runtime']> = {},
): AgentJobUsageApi['runtime'] {
  return {
    input_tokens: null,
    output_tokens: null,
    cache_read_tokens: null,
    cache_write_tokens: null,
    reasoning_tokens: null,
    prompt_tokens: null,
    ...counters,
  };
}

/** A conversation's totals. */
export function threadStats(fields: Partial<AgentThreadStatsApi> = {}): AgentThreadStatsApi {
  return {
    ...runtimeUsage(),
    turns: 1,
    uncached_input_tokens: null,
    cache_hit_ratio: null,
    output_tokens_per_second: null,
    ...fields,
  };
}

/** An active memory the owner wrote, never used. */
export function agentMemory(fields: Partial<AgentMemory> = {}): AgentMemory {
  return {
    id: 'mem_1',
    repo: null,
    content: 'Remember this.',
    description: '',
    origin: 'manual',
    status: 'active',
    version: 1,
    last_used_at: null,
    archived_at: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    source_job_ids: [],
    ...fields,
  };
}

/** The user's scope, memory on, with nothing saved. */
export function agentMemoryScope(fields: Partial<AgentMemoryScope> = {}): AgentMemoryScope {
  return {
    repo: null,
    enabled: true,
    native_import: false,
    memories: [],
    pending: [],
    archived: [],
    archived_next_cursor: null,
    ...fields,
  };
}

/** A single-choice question that also takes the owner's own words. */
export function agentQuestion(fields: Partial<AgentQuestionApi> = {}): AgentQuestionApi {
  return {
    id: 'q1',
    header: '',
    question: 'Which one?',
    multiple: false,
    options: [],
    allow_custom: true,
    kind: null,
    ...fields,
  };
}
