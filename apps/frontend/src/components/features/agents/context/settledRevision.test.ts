// A settlement must move the File Activity revision even though the turn row existed while the turn
// ran, so that a pending operation is read again.
import { describe, expect, it } from 'vitest';

import type { ContextTurnApi } from '@/lib/api/agents';
import { contextPoint, threadContext } from '@/test/threadContext';
import { settledRevision } from './ContextView';

function turn(overrides: Partial<ContextTurnApi> = {}): ContextTurnApi {
  return {
    job_id: 'j1',
    turn_no: 1,
    state: 'running',
    requests: 2,
    ...overrides,
  };
}

const view = (count: number, ...turns: ContextTurnApi[]) =>
  threadContext({
    requests: Array.from({ length: count }, (_, index) => contextPoint(index)),
    turns,
  });

describe('settledRevision', () => {
  it('changes when the same turn settles, with its count unchanged', () => {
    const running = view(2, turn());
    const settled = view(2, turn({ state: 'succeeded' }));
    expect(settled.turns.length).toBe(running.turns.length);
    expect(settledRevision(settled)).not.toBe(settledRevision(running));
  });

  it('changes when a settled turn gains a request', () => {
    const before = view(2, turn({ state: 'succeeded' }));
    const after = view(3, turn({ state: 'succeeded', requests: 3 }));
    expect(settledRevision(after)).not.toBe(settledRevision(before));
  });

  it('changes when a new turn is recorded', () => {
    const one = view(2, turn({ state: 'succeeded' }));
    const two = view(2, turn({ state: 'succeeded' }), turn({ state: 'succeeded' }));
    expect(settledRevision(two)).not.toBe(settledRevision(one));
  });
});
