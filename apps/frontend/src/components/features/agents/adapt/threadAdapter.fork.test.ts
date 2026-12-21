import { describe, expect, it } from 'vitest';
import { jobRow } from '@/test/agentJobs';
import { displayHistoryTurn } from './threadAdapter';

describe('a stored turn’s Fork', () => {
  it('carries the server’s reason the turn cannot be forked', () => {
    const turn = displayHistoryTurn(
      jobRow({ native_fork_available: false, native_fork_unavailable: 'running' }),
      [],
      [],
    );
    expect(turn).toMatchObject({ forkable: false, forkUnavailable: 'running' });
  });

  it('has no reason when the turn can be forked', () => {
    const turn = displayHistoryTurn(jobRow({ native_fork_available: true }), [], []);
    expect(turn.forkable).toBe(true);
    expect(turn).not.toHaveProperty('forkUnavailable');
  });
});
