import { describe, expect, it } from 'vitest';
import { jobRow } from '@/test/agentJobs';
import { attemptLog, text } from '@/test/trajectories';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';
import { copiedRows, forkAnchorOf, inheritedSteps, withInheritedSteps } from './forkLineage';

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

  it('gives each inherited prompt to the turn that ran it, else to the one its row copies', () => {
    const ran = attemptLog([text('Done')], { job_id: 'grandparent-1', turn_no: 1 });
    const steps = inheritedSteps([ran], copiedRows(ROWS));
    expect(steps.map(({ jobId, turnNo, detail }) => [jobId, turnNo, detail])).toEqual([
      ['grandparent-1', 1, 'First'],
      ['grandparent-1', 1, 'Done'],
      ['parent-2', 2, 'Second'],
    ]);
    expect(steps[0].at).toBe('2026-12-01T00:00:00Z');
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
