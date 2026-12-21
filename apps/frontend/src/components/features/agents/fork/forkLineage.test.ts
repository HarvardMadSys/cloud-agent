import { describe, expect, it } from 'vitest';
import type { AgentThreadEventApi } from '@/lib/api/agents';
import { jobRow } from '@/test/agentJobs';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';
import {
  copiedRows,
  forkAnchorOf,
  inheritedContext,
  inheritedEvents,
  withInheritedSteps,
} from './forkLineage';

const ROWS = [
  jobRow({ id: 'own-3', turn_no: 3, task_prompt: 'Own turn' }),
  jobRow({ id: 'copy-2', turn_no: 2, task_prompt: 'Second', forked_from_job_id: 'parent-2' }),
  jobRow({
    id: 'copy-1',
    turn_no: 1,
    task_prompt: 'First',
    created_at: '2026-12-01T00:00:00Z',
    forked_from_job_id: 'parent-1',
  }),
];

function event(id: number, jobId: string, turnNo: number): AgentThreadEventApi {
  return { id, job_id: jobId, turn_no: turnNo } as AgentThreadEventApi;
}

describe('a fork’s lineage', () => {
  it('lists the copied rows oldest first', () => {
    expect(copiedRows(ROWS).map((row) => row.id)).toEqual(['copy-1', 'copy-2']);
  });

  it('names the turn it was forked from by its membership, else by its newest copied row', () => {
    const copied = copiedRows(ROWS);
    expect(forkAnchorOf({ forkSourceJobId: 'anchor' }, copied)).toBe('anchor');
    expect(forkAnchorOf({}, copied)).toBe('parent-2');
    expect(forkAnchorOf({}, [])).toBeUndefined();
  });

  it('keeps a parent’s events only up to the fork point', () => {
    const events = [event(1, 'parent-1', 1), event(2, 'parent-2', 2), event(3, 'parent-3', 3)];
    expect(inheritedEvents(events, 2).map((item) => item.id)).toEqual([1, 2]);
  });

  it('names each inherited prompt by the job its events name, else by the row it copies', () => {
    const context = inheritedContext(copiedRows(ROWS), [event(9, 'grandparent-1', 1)]);
    expect(context.inputs).toEqual([
      { jobId: 'grandparent-1', turnNo: 1, text: 'First', at: '2026-12-01T00:00:00Z' },
      { jobId: 'parent-2', turnNo: 2, text: 'Second', at: null },
    ]);
    expect(context.isAttemptActive('parent-2', 1)).toBe(false);
  });

  it('puts inherited steps first and drops the copied rows’ own steps', () => {
    const own = [
      { key: 'copy', jobId: 'copy-1' },
      { key: 'own', jobId: 'own-3' },
    ] as TrajectoryStep[];
    const inherited = [{ key: 'parent', jobId: 'parent-1' }] as TrajectoryStep[];
    expect(
      withInheritedSteps(own, inherited, new Set(['copy-1', 'copy-2'])).map((step) => step.key),
    ).toEqual(['parent', 'own']);
  });
});
