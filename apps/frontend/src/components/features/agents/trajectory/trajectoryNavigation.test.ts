import { describe, expect, it } from 'vitest';

import type { ToldSpan } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { answer, attemptLog, call, happened, ownerMessage, text } from '@/test/trajectories';
import {
  adjacentRun,
  adjacentStep,
  applyStepFilter,
  filterCounts,
  isStepAnchor,
  nextError,
  stepAnchor,
  stepCopyText,
  stepFromAnchor,
  withContext,
} from './trajectoryNavigation';
import { createStepsReader, type StepTurn, type TrajectoryStep } from './trajectorySteps';
import { executionSteps } from './trajectoryStepText';

const FAILED = { state: 'failed' } as const;
const FAILED_BUILD = call('Bash', { command: 'make' }, 'make: *** Error 2', FAILED);

const FIRST = attemptLog([
  ...answer(1, [text('Building it.'), FAILED_BUILD]),
  ownerMessage('Use the release profile.'),
]);
const SECOND = attemptLog(
  [
    text('Reading the manifest.'),
    call('Read', { path: 'Cargo.toml' }, '[package]'),
    call('Bash', { command: 'pip install x' }, 'No matching', FAILED),
  ],
  { attempt_id: 2, job_id: 'ajob_2', turn_no: 2 },
);

const row = (turn: number, task_prompt: string): StepTurn =>
  jobRow({
    id: `ajob_${turn}`,
    turn_no: turn,
    state: 'succeeded',
    current_attempt_id: turn,
    task_prompt,
  });

/**
 * Two runs, each opened by its prompt. The first runs a build that fails and takes a steer; the
 * second reads a file and fails a pip install.
 */
const twoRuns = () =>
  createStepsReader()(withRead(NO_TRAJECTORY, [FIRST, SECOND]), [
    row(1, 'Build the project'),
    row(2, 'Now add the dependency'),
  ]);

const labels = (steps: TrajectoryStep[]) => steps.map(({ label }) => label);

describe('step filters', () => {
  it('keep failed steps by status, whatever their text says', () => {
    const steps = twoRuns();
    const errors = applyStepFilter(steps, 'errors');

    expect(errors.map((step) => step.detail)).toEqual([
      expect.stringContaining('make'),
      expect.stringContaining('pip install'),
    ]);
    expect(errors.every((step) => !/failed/i.test(`${step.label} ${step.detail}`))).toBe(true);
  });

  it('keep one lane each: the user’s prompts with their steers, the assistant, the tools', () => {
    const steps = twoRuns();

    expect(labels(applyStepFilter(steps, 'tools'))).toEqual(['Bash', 'Read', 'Bash']);
    expect(applyStepFilter(steps, 'model').every((step) => step.lane === 'model')).toBe(true);
    expect(applyStepFilter(steps, 'input').map((step) => step.detail)).toEqual([
      'Build the project',
      expect.stringContaining('release profile'),
      'Now add the dependency',
    ]);
    expect(filterCounts(steps)).toEqual({ errors: 2, input: 3, model: 2, tools: 3, other: 0 });
    expect(applyStepFilter(steps, null)).toBe(steps);
  });

  it('count every step on one lane, so the lane chips add up to the step count', () => {
    const spans = [
      ...answer(1, [
        text('Fixing it.'),
        FAILED_BUILD,
        call('Edit', { file_path: 'a.ts' }, 'No changes to make', { facts: { status: 'skipped' } }),
      ]),
      happened('usage'),
      happened('error', {}, { ...FAILED, output: '1 tool call failed' }),
    ];
    const trajectory = withRead(NO_TRAJECTORY, [attemptLog(spans)]);
    const steps = executionSteps(createStepsReader()(trajectory, [row(1, 'Fix the build')]));
    const counts = filterCounts(steps);

    expect(counts).toEqual({ errors: 1, input: 1, model: 1, tools: 2, other: 1 });
    expect(counts.input + counts.model + counts.tools + counts.other).toBe(steps.length);
    expect(labels(applyStepFilter(steps, 'errors'))).toEqual(['Bash']);
    expect(steps.find((step) => step.label === 'Edit')?.status).toBe('skipped');
  });
});

describe('moving between steps', () => {
  it('goes to the next and previous listed step, and starts at an end without a selection', () => {
    const steps = twoRuns();

    expect(adjacentStep(steps, steps, null, 1)).toBe(steps[0]);
    expect(adjacentStep(steps, steps, null, -1)).toBe(steps.at(-1));
    expect(adjacentStep(steps, steps, steps[1].key, 1)).toBe(steps[2]);
    expect(adjacentStep(steps, steps, steps[1].key, -1)).toBe(steps[0]);
    expect(adjacentStep(steps, steps, steps.at(-1)!.key, 1)).toBeUndefined();
  });

  it('goes from a step the filter hides to the nearest listed one past it', () => {
    const steps = twoRuns();
    const tools = applyStepFilter(steps, 'tools');
    const steer = steps.find((step) => step.steer)!;

    expect(adjacentStep(steps, tools, steer.key, 1)?.label).toBe('Read');
    expect(adjacentStep(steps, tools, steer.key, -1)?.detail).toContain('make');
  });

  it('goes to the next failed step, and wraps past the last', () => {
    const steps = twoRuns();
    const [build, pip] = applyStepFilter(steps, 'errors');

    expect(nextError(steps, steps, null)).toBe(build);
    expect(nextError(steps, steps, build.key)).toBe(pip);
    expect(nextError(steps, steps, pip.key)).toBe(build);
    expect(nextError(steps, applyStepFilter(steps, 'model'), null)).toBeUndefined();
  });

  it('goes to the first step of the next and previous run', () => {
    const steps = twoRuns();
    const firstOfSecond = steps.find((step) => step.turnNo === 2)!;

    expect(adjacentRun(steps, steps, null, 1)).toBe(steps[0]);
    expect(adjacentRun(steps, steps, null, -1)).toBe(firstOfSecond);
    expect(adjacentRun(steps, steps, steps[2].key, 1)).toBe(firstOfSecond);
    expect(adjacentRun(steps, steps, steps.at(-1)!.key, -1)).toBe(steps[0]);
    expect(adjacentRun(steps, steps, steps.at(-1)!.key, 1)).toBeUndefined();
  });

  it('goes from a step the filter hides to the next failure and to the runs around it', () => {
    const steps = twoRuns();
    const tools = applyStepFilter(steps, 'tools');
    const [build, pip] = applyStepFilter(steps, 'errors');
    const steer = steps.find((step) => step.steer)!;
    const reading = steps.find((step) => step.turnNo === 2 && step.kind === 'assistant')!;

    expect(nextError(steps, tools, steer.key)).toBe(pip);
    expect(adjacentRun(steps, tools, reading.key, -1)).toBe(build);
    expect(adjacentRun(steps, tools, reading.key, 1)).toBeUndefined();
    expect(adjacentRun(steps, tools, steer.key, 1)?.label).toBe('Read');
    expect(adjacentRun(steps, tools, steer.key, -1)).toBeUndefined();
  });
});

describe('a step’s address', () => {
  it('names the run and the step’s place in its attempt, and leads back to it', () => {
    const steps = twoRuns();
    expect(steps.map(stepAnchor)).toEqual([
      'run-1/step-user',
      'run-1/step-1:1',
      'run-1/step-1:3',
      'run-1/step-1:4',
      'run-2/step-user',
      'run-2/step-2:1',
      'run-2/step-2:2',
      'run-2/step-2:3',
    ]);
    for (const step of steps) {
      expect(isStepAnchor(`#${stepAnchor(step)}`)).toBe(true);
      expect(stepFromAnchor(steps, `#${stepAnchor(step)}`)).toBe(step);
    }
  });

  it('stays the same when earlier runs are read', () => {
    const [read] = createStepsReader()(withRead(NO_TRAJECTORY, [SECOND]), []);
    expect(stepFromAnchor(twoRuns(), stepAnchor(read))?.detail).toBe('Reading the manifest.');
  });

  it('leads nowhere when the conversation has no such step', () => {
    const steps = twoRuns();
    expect(stepFromAnchor(steps, '#run-1/step-2:1')).toBeUndefined();
    expect(stepFromAnchor(steps, '#run-9/step-user')).toBeUndefined();
    // The address of a step as it was once named.
    expect(stepFromAnchor(steps, '#run-1/step-tool:1:call%2F1')).toBeUndefined();
    expect(stepFromAnchor(steps, '#section-2')).toBeUndefined();
    expect(isStepAnchor('#section-2')).toBe(false);
  });
});

describe('a copied step', () => {
  it('is its spans, one on a line, and a prompt its text', () => {
    const steps = twoRuns();
    const spansOf = (step: TrajectoryStep) =>
      stepCopyText(step)
        .split('\n')
        .map((line) => JSON.parse(line) as ToldSpan);
    expect(stepCopyText(steps[0])).toBe('Build the project');
    expect(spansOf(steps[1])).toEqual(FIRST.spans.slice(0, 2));
    expect(spansOf(steps[2])).toEqual([FIRST.spans[2]]);
  });
});

describe('a match’s context', () => {
  const steps = 'abcdefgh'.split('').map((key) => ({ key }) as TrajectoryStep);
  const shownFor = (matches: string) => {
    const { shown, context } = withContext(
      steps,
      steps.filter((step) => matches.includes(step.key)),
    );
    return [shown.map((step) => step.key).join(''), [...context].join('')];
  };

  it('is the step before and the step after it, shared where two matches are close', () => {
    expect(shownFor('b')).toEqual(['abc', 'ac']);
    expect(shownFor('bd')).toEqual(['abcde', 'ace']);
    expect(shownFor('bc')).toEqual(['abcd', 'ad']);
    expect(shownFor('ah')).toEqual(['abgh', 'bg']);
  });

  it('is empty when nothing matches, and when everything does', () => {
    expect(shownFor('')).toEqual(['', '']);
    expect(shownFor('abcdefgh')).toEqual(['abcdefgh', '']);
  });
});
