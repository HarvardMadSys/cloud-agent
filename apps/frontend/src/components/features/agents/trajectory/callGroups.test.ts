import { describe, expect, it } from 'vitest';

import { callGroups, startsOpen } from './callGroups';
import type { TodoSection } from './planSections';
import { trajectoryRows } from './trajectoryRows';
import type { TrajectoryStep } from './trajectorySteps';

function call(key: string, toolName: string, more: Partial<TrajectoryStep> = {}): TrajectoryStep {
  return {
    key,
    jobId: 'job',
    turnNo: 1,
    kind: 'tool',
    toolName,
    parentKey: 'message-1',
    status: 'completed',
    ...more,
  } as TrajectoryStep;
}
const message = (key: string) =>
  ({ key, jobId: 'job', turnNo: 1, kind: 'assistant', status: 'completed' }) as TrajectoryStep;

function grouped(steps: TrajectoryStep[], sectionOf = new Map<string, TodoSection>()) {
  const groupOf = callGroups(trajectoryRows(steps).rows, sectionOf);
  return steps.map((step) => groupOf.get(step.key)?.key ?? null);
}

describe('groups of repeated calls', () => {
  it('folds three or more calls of one tool by one message, named by the first', () => {
    const steps = [
      message('message-1'),
      call('a', 'TaskCreate'),
      call('b', 'TaskCreate'),
      call('c', 'TaskCreate'),
      call('d', 'Bash'),
    ];
    expect(grouped(steps)).toEqual([null, 'calls:a', 'calls:a', 'calls:a', null]);
  });

  it('leaves two calls as rows', () => {
    expect(grouped([call('a', 'Read'), call('b', 'Read'), call('c', 'Bash')])).toEqual([
      null,
      null,
      null,
    ]);
  });

  it('ends a group at another tool, another message, another turn and another to-do', () => {
    const three = (prefix: string, more: Partial<TrajectoryStep> = {}) =>
      ['1', '2', '3'].map((n) => call(`${prefix}${n}`, 'Read', more));
    // Two messages' calls are two groups, not one of six.
    expect(
      grouped([...three('a'), ...three('b', { parentKey: 'message-2' })]).filter(Boolean),
    ).toEqual(['calls:a1', 'calls:a1', 'calls:a1', 'calls:b1', 'calls:b1', 'calls:b1']);
    // A turn's first row starts its own.
    expect(
      grouped([call('a', 'Read'), call('b', 'Read'), call('c', 'Read', { turnNo: 2 })]),
    ).toEqual([null, null, null]);
    // Calls of two to-dos stay under their own headers.
    const steps = [...three('a'), ...three('b')];
    const first = { key: 'section:a1', jobId: 'job', steps: steps.slice(0, 2) } as TodoSection;
    const sectionOf = new Map(first.steps.map((step) => [step.key, first]));
    expect(grouped(steps, sectionOf)).toEqual([
      null,
      null,
      'calls:a3',
      'calls:a3',
      'calls:a3',
      'calls:a3',
    ]);
  });

  it('never groups a call without a recorded message, or a step that is not a call', () => {
    const loose = ['a', 'b', 'c'].map((key) => call(key, 'Bash', { parentKey: undefined }));
    expect(grouped(loose)).toEqual([null, null, null]);
    expect(grouped([message('a'), message('b'), message('c')])).toEqual([null, null, null]);
  });

  it('starts open when a call failed or has not ended', () => {
    const steps = [call('a', 'Bash'), call('b', 'Bash'), call('c', 'Bash')];
    expect(startsOpen({ key: 'calls:a', steps })).toBe(false);
    expect(
      startsOpen({ key: 'calls:a', steps: [...steps, call('d', 'Bash', { status: 'failed' })] }),
    ).toBe(true);
    expect(
      startsOpen({ key: 'calls:a', steps: [...steps, call('d', 'Bash', { status: 'waiting' })] }),
    ).toBe(true);
  });
});
