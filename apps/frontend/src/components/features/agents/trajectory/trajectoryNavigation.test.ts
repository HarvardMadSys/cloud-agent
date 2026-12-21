import { describe, expect, it } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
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
import { executionSteps } from './trajectoryStepText';
import { buildTrajectorySteps, type TrajectoryStep } from './trajectorySteps';

function stored(
  id: number,
  event_type: string,
  payload: Record<string, unknown>,
  over: Partial<AgentThreadEventApi> = {},
): AgentThreadEventApi {
  return {
    id,
    job_id: 'job-1',
    turn_no: 1,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: null,
    ...over,
  };
}

/**
 * Two runs, each opened by its prompt. The first runs a build that fails and
 * takes a steer; the second reads a file and fails a pip install.
 */
function twoRuns(): TrajectoryStep[] {
  const second = { job_id: 'job-2', turn_no: 2 };
  return buildTrajectorySteps(
    [
      stored(1, 'message', { text: 'Building it.', usage_id: 'm1' }),
      stored(2, 'tool_use', { id: 't1', name: 'Bash', input: { command: 'make' } }),
      stored(3, 'tool_result', { tool_use_id: 't1', content: 'make: *** Error 2', is_error: true }),
      stored(4, 'user_message', { text: 'Use the release profile.' }),
      stored(5, 'message', { text: 'Reading the manifest.', usage_id: 'm2' }, second),
      stored(6, 'tool_use', { id: 't1', name: 'Read', input: { path: 'Cargo.toml' } }, second),
      stored(7, 'tool_result', { tool_use_id: 't1', content: '[package]' }, second),
      stored(
        8,
        'tool_use',
        { id: 't2', name: 'Bash', input: { command: 'pip install x' } },
        second,
      ),
      stored(
        9,
        'tool_result',
        { tool_use_id: 't2', content: 'No matching', is_error: true },
        second,
      ),
    ],
    {
      isAttemptActive: () => false,
      inputs: [
        { jobId: 'job-1', turnNo: 1, text: 'Build the project', at: null },
        { jobId: 'job-2', turnNo: 2, text: 'Now add the dependency', at: null },
      ],
    },
  );
}

const keys = (steps: (TrajectoryStep | undefined)[]) => steps.map((step) => step?.label);

describe('step filters', () => {
  it('keep failed steps by status, whatever their text says', () => {
    const steps = twoRuns();
    const errors = applyStepFilter(steps, 'errors');

    expect(errors.map((step) => step.detail)).toEqual([
      expect.stringContaining('make'),
      expect.stringContaining('pip install'),
    ]);
    // A search for "failed" would match neither: neither row says it.
    expect(errors.every((step) => !/failed/i.test(`${step.label} ${step.detail}`))).toBe(true);
  });

  it('keep one lane each: the user’s prompts with their steers, the assistant, the tools', () => {
    const steps = twoRuns();

    expect(keys(applyStepFilter(steps, 'tools'))).toEqual(['Bash', 'Read', 'Bash']);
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
    // A completed run that went on past a failed call, whose outcome is on Other,
    // and an edit that had nothing to change, which is no error.
    const steps = executionSteps(
      buildTrajectorySteps(
        [
          stored(1, 'message', { text: 'Fixing it.', usage_id: 'm1' }),
          stored(2, 'tool_use', { id: 't1', name: 'Bash', input: { command: 'make' } }),
          stored(3, 'tool_result', { tool_use_id: 't1', content: 'Error 2', is_error: true }),
          stored(4, 'tool_use', {
            id: 't2',
            name: 'Edit',
            input: { file_path: 'a.ts', old_string: 'x', new_string: 'x' },
          }),
          stored(5, 'tool_result', {
            tool_use_id: 't2',
            content: '<tool_use_error>No changes to make: old_string and new_string are the same.',
            is_error: true,
            native_tool_status: 'skipped',
          }),
          stored(6, 'error', { detail: '1 tool call failed', first: 'Error 2' }),
        ],
        {
          isAttemptActive: () => false,
          inputs: [{ jobId: 'job-1', turnNo: 1, text: 'Fix the build', at: null }],
          attemptOutcome: () => 'completed',
        },
      ),
    );
    const counts = filterCounts(steps);

    expect(counts).toEqual({ errors: 1, input: 1, model: 1, tools: 2, other: 1 });
    expect(counts.input + counts.model + counts.tools + counts.other).toBe(steps.length);
    expect(keys(applyStepFilter(steps, 'errors'))).toEqual(['Bash']);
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
    const steer = steps.find((step) => step.sourceEvents[0]?.event_type === 'user_message')!;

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
    const steer = steps.find((step) => step.sourceEvents[0]?.event_type === 'user_message')!;
    const reading = steps.find((step) => step.turnNo === 2 && step.kind === 'assistant')!;

    // e: the failure after the hidden steer, not the first one in the list.
    expect(nextError(steps, tools, steer.key)).toBe(pip);
    // ] and [: the runs on either side of the hidden step's own run.
    expect(adjacentRun(steps, tools, reading.key, -1)).toBe(build);
    expect(adjacentRun(steps, tools, reading.key, 1)).toBeUndefined();
    expect(adjacentRun(steps, tools, steer.key, 1)?.label).toBe('Read');
    expect(adjacentRun(steps, tools, steer.key, -1)).toBeUndefined();
  });
});

describe('a step’s address', () => {
  it('names the run and the step’s identity without the run’s job id', () => {
    const steps = twoRuns();
    const pip = applyStepFilter(steps, 'errors')[1];

    expect(stepAnchor(pip)).toBe('run-2/step-tool:1:t2');
    expect(stepAnchor(steps[0])).toBe('run-1/step-user');
    for (const step of steps) {
      expect(isStepAnchor(`#${stepAnchor(step)}`)).toBe(true);
      expect(stepFromAnchor(steps, `#${stepAnchor(step)}`)).toBe(step);
    }
  });

  it('tells apart the same call id in two runs, and stays the same when history grows', () => {
    const steps = twoRuns();
    const read = steps.find((step) => step.label === 'Read')!;
    const make = steps.find((step) => step.turnNo === 1 && step.label === 'Bash')!;

    // Both calls are `t1` of attempt 1; the run number tells them apart.
    expect(stepAnchor(make)).toBe('run-1/step-tool:1:t1');
    expect(stepAnchor(read)).toBe('run-2/step-tool:1:t1');
    // Without the first run, the second's steps renumber; their addresses do not move.
    const later = steps.filter((step) => step.turnNo === 2);
    expect(stepFromAnchor(later, `#${stepAnchor(read)}`)).toBe(read);
  });

  it('carries an id with characters an address reserves, and refuses what is not one', () => {
    const steps = buildTrajectorySteps([
      stored(1, 'tool_use', { id: 'call/1 #a', name: 'Bash', input: {} }),
    ]);

    expect(stepAnchor(steps[0])).toBe('run-1/step-tool:1:call%2F1%20%23a');
    expect(stepFromAnchor(steps, `#${stepAnchor(steps[0])}`)).toBe(steps[0]);
    expect(stepFromAnchor(steps, '#run-1/step-%E0%A4%A')).toBeUndefined();
    expect(stepFromAnchor(steps, '#run-2/step-tool:1:call%2F1%20%23a')).toBeUndefined();
    expect(isStepAnchor('#section-2')).toBe(false);
  });

  it('copies a step as its stored records, and a prompt recorded on its run as its text', () => {
    const steps = twoRuns();
    const make = steps.find((step) => step.turnNo === 1 && step.label === 'Bash')!;

    expect(stepCopyText(steps[0])).toBe('Build the project');
    expect(
      stepCopyText(make)
        .split('\n')
        .map((line) => JSON.parse(line).id),
    ).toEqual([2, 3]);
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
