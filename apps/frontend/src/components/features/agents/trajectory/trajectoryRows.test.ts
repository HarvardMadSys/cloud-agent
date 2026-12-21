import { describe, expect, it } from 'vitest';
import { trajectoryRows } from './trajectoryRows';
import type { TrajectoryStep } from './trajectorySteps';

function step(key: string, jobId: string, turnNo: number): TrajectoryStep {
  return { key, jobId, turnNo } as TrajectoryStep;
}

const INHERITED = [step('p1', 'parent-1', 1), step('p2', 'parent-2', 2)];
const OWN = [step('o1', 'fork-3', 3), step('o2', 'fork-3', 3)];

describe('trajectory rows', () => {
  it('starts a turn where the turn number changes, with Run details, for a task that is not a fork', () => {
    const { rows, dividerAfter } = trajectoryRows(OWN);
    expect(
      rows.map((row) => [row.startsTurn, row.runDetails, row.tone, row.dividerBefore]),
    ).toEqual([
      [true, true, '', false],
      [false, true, '', false],
    ]);
    expect(dividerAfter).toBe(false);
  });

  it('fades a fork’s inherited steps, without Run details, and puts the divider above its own', () => {
    const { rows, dividerAfter } = trajectoryRows([...INHERITED, ...OWN], INHERITED);
    expect(rows.map((row) => row.dividerBefore)).toEqual([false, false, true, false]);
    expect(rows.map((row) => row.runDetails)).toEqual([false, false, true, true]);
    expect(rows[0].tone).toContain('opacity-60');
    expect(rows[2].tone).toBe('');
    expect(dividerAfter).toBe(false);
  });

  it('starts the fork’s own turn again below the divider, even with the same number', () => {
    const own = [step('o1', 'fork-2', 2)];
    const { rows } = trajectoryRows([...INHERITED, ...own], INHERITED);
    expect(rows[2]).toMatchObject({ startsTurn: true, dividerBefore: true });
  });

  it('puts the divider after the list when none of the fork’s own steps is on screen', () => {
    expect(trajectoryRows(INHERITED, INHERITED).dividerAfter).toBe(true);
    expect(trajectoryRows([], INHERITED).dividerAfter).toBe(true);
  });

  it('puts the divider first when a search hides every inherited step', () => {
    const { rows } = trajectoryRows(OWN, INHERITED);
    expect(rows[0].dividerBefore).toBe(true);
  });
});
