// A settlement must move the File Activity revision even though the turn row existed while the turn
// ran, so that a pending operation is read again.
import { describe, expect, it } from 'vitest';

import type { ContextPointApi, ContextTurnApi, ThreadContextApi } from '@/lib/api/agents/context';
import { settledRevision } from '@/components/features/agents/context/ContextView';

function turn(overrides: Partial<ContextTurnApi> = {}): ContextTurnApi {
  return {
    job_id: 'j1',
    turn_no: 1,
    state: 'running',
    requests: 2,
    ...overrides,
  };
}

function point(seq: number): ContextPointApi {
  return {
    index: seq,
    job_id: 'j1',
    turn_no: 1,
    attempt_id: 1,
    seq,
    event_id: seq,
    at: '2026-10-31T08:00:00Z',
    prompt_tokens: 10,
    cache_read_tokens: null,
    cache_write_tokens: null,
    uncached_input_tokens: null,
    output_tokens: null,
    context_window: null,
    model: 'm',
    delta_tokens: null,
    after_compaction: false,
    categories: null,
    step_ms: null,
    usage_id: null,
  };
}

function view(overrides: Partial<ThreadContextApi> = {}): ThreadContextApi {
  return {
    thread_id: 't1',
    generated_at: '2026-10-31T09:00:00Z',
    latest: null,
    peak: null,
    turns: [turn()],
    requests: [point(1), point(2)],
    compactions: [],
    coverage: {
      attempts_observed: 1,
      main_requests: 2,
      subagent_requests: 0,
    },
    category_keys: [],
    tokens: null,
    events: [],
    event_counts: { injection: 0, compaction: 0, prune: 0, model_switch: 0, mode: 0 },
    events_omitted: 0,
    event_capabilities: [],
    ...overrides,
  };
}

describe('settledRevision', () => {
  it('changes when the same turn settles, with its count unchanged', () => {
    const running = view();
    const settled = view({ turns: [turn({ state: 'succeeded' })] });
    expect(settled.turns.length).toBe(running.turns.length);
    expect(settledRevision(settled)).not.toBe(settledRevision(running));
  });

  it('changes when a settled turn gains a request', () => {
    const before = view({ turns: [turn({ state: 'succeeded' })] });
    const after = view({
      turns: [turn({ state: 'succeeded', requests: 3 })],
      requests: [point(1), point(2), point(3)],
    });
    expect(settledRevision(after)).not.toBe(settledRevision(before));
  });

  it('changes when a new turn is recorded', () => {
    const one = view({ turns: [turn({ state: 'succeeded' })] });
    const two = view({
      turns: [turn({ state: 'succeeded' }), turn({ state: 'succeeded' })],
    });
    expect(settledRevision(two)).not.toBe(settledRevision(one));
  });
});
