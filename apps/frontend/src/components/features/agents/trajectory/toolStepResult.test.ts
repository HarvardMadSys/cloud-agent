import { describe, expect, it } from 'vitest';

import type { Translator } from '@/lib/i18n/translate';

import { stripAnsi } from './ansi';
import { delegationResultState, resultEmptyText } from './toolStepResult';
import type { StepStatus, TrajectoryStep } from './trajectorySteps';

/** Says the key it is given, so a test names what the viewer would say. */
const t: Translator = (key) => key;

/** A call with only the fields these helpers read. */
const step = (status: StepStatus, text?: string) =>
  ({
    status,
    ...(text === undefined ? {} : { result: { text, isError: false, exitCode: null } }),
  }) as TrajectoryStep;

describe('stripAnsi', () => {
  it('leaves text without escapes as it is', () => {
    expect(stripAnsi('plain output')).toBe('plain output');
    expect(stripAnsi('')).toBe('');
  });

  it('drops color escapes', () => {
    expect(stripAnsi('\u001b[31mfailed\u001b[0m: 2 tests')).toBe('failed: 2 tests');
  });

  it('drops the single-byte control sequence introducer too', () => {
    expect(stripAnsi('\u009b1;32mok')).toBe('ok');
  });

  it('reads each text afresh, whatever the text before it held', () => {
    expect(stripAnsi('\u001b[1mone\u001b[0m')).toBe('one');
    expect(stripAnsi('\u001b[1mtwo\u001b[0m')).toBe('two');
    expect(stripAnsi('three')).toBe('three');
    expect(stripAnsi('\u001b[4mfour')).toBe('four');
  });
});

describe('resultEmptyText', () => {
  it('is the recorded text', () => {
    expect(resultEmptyText(step('completed', 'done'), t)).toBe('done');
  });

  it('says that the tool returned nothing, once it returned', () => {
    expect(resultEmptyText(step('completed', ''), t)).toBe('stepDetails.noOutput');
    expect(resultEmptyText(step('waiting'), t)).toBe('');
  });
});

describe('delegationResultState', () => {
  it("is the step's own status while it waits, or after it was stopped or failed", () => {
    for (const status of ['cancelled', 'waiting', 'failed'] as const) {
      expect(delegationResultState(step(status))).toBe(status);
      expect(delegationResultState(step(status, 'partial'))).toBe(status);
    }
  });

  it('is received when a result was recorded, and not recorded otherwise', () => {
    for (const status of ['completed', 'recorded', 'skipped'] as const) {
      expect(delegationResultState(step(status, ''))).toBe('received');
      expect(delegationResultState(step(status))).toBe('not_recorded');
    }
    expect(delegationResultState(step('not_recorded'))).toBe('not_recorded');
  });
});
