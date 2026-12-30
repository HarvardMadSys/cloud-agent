import { expect, it } from 'vitest';

import { attemptLog, call, text, thinking, told } from '@/test/trajectories';
import { stepsOf } from '@/test/trajectoryHarness';
import { stepOfSpan } from './trajectoryNavigation';

const STEPS = stepsOf([
  attemptLog([
    told('answer'),
    thinking('Look at the tests.', { parent: 1 }),
    text('I run them.', { parent: 1 }),
    call('Bash', { command: 'pytest -q' }, 'ok', { parent: 1 }),
  ]),
  attemptLog([call('Read', { file_path: '/work/a.ts' }, 'a')], { attempt_id: 2, attempt_no: 2 }),
]);

it('finds the step of a call by its attempt and number', () => {
  expect(stepOfSpan(STEPS, '1:4')).toMatchObject({ kind: 'tool', attemptId: 1, toolName: 'Bash' });
  expect(stepOfSpan(STEPS, '2:1')).toMatchObject({ kind: 'tool', attemptId: 2, toolName: 'Read' });
});

it('finds the answer that holds a text without a step of its own', () => {
  expect(STEPS.map(({ key }) => key)).not.toContain('1:3');
  expect(stepOfSpan(STEPS, '1:3')).toMatchObject({ key: '1:1', kind: 'assistant' });
});

it('finds nothing for a span that is not among the steps', () => {
  expect(stepOfSpan(STEPS, '1:9')).toBeUndefined();
});
