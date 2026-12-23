import { describe, expect, it } from 'vitest';

import type { Translator } from '@/lib/i18n/translate';

import { stripAnsi } from './ansi';
import { delegationResultState, resultEmptyText } from './toolStepResult';
import type { StepStatus, ToolResultView, TrajectoryStep } from './trajectorySteps';

/** Says the key it is given, so a test names what the viewer would say. */
const t: Translator = (key) => key;

/** A tool step with only the fields these helpers read. */
function step(
  status: StepStatus,
  overrides: { result?: Partial<ToolResultView>; ambiguity?: TrajectoryStep['ambiguity'] } = {},
): TrajectoryStep {
  const { result, ambiguity } = overrides;
  return {
    key: 'tool-1',
    kind: 'tool',
    status,
    ...(result
      ? { result: { text: '', isError: false, exitCode: null, eventIds: [], ...result } }
      : {}),
    ...(ambiguity ? { ambiguity } : {}),
  } as TrajectoryStep;
}

describe('stripAnsi', () => {
  it('leaves text without escapes as it is', () => {
    expect(stripAnsi('plain output')).toEqual({ text: 'plain output', stripped: false });
    expect(stripAnsi('')).toEqual({ text: '', stripped: false });
  });

  it('drops color escapes and says so', () => {
    expect(stripAnsi('\u001b[31mfailed\u001b[0m: 2 tests')).toEqual({
      text: 'failed: 2 tests',
      stripped: true,
    });
  });

  it('drops the single-byte control sequence introducer too', () => {
    expect(stripAnsi('\u009b1;32mok')).toEqual({ text: 'ok', stripped: true });
  });

  it('reads each text afresh, whatever the text before it held', () => {
    expect(stripAnsi('\u001b[1mone\u001b[0m').stripped).toBe(true);
    expect(stripAnsi('\u001b[1mtwo\u001b[0m')).toEqual({ text: 'two', stripped: true });
    expect(stripAnsi('three')).toEqual({ text: 'three', stripped: false });
    expect(stripAnsi('\u001b[4mfour')).toEqual({ text: 'four', stripped: true });
  });
});

describe('resultEmptyText', () => {
  it('is empty when no result was recorded', () => {
    expect(resultEmptyText(step('waiting'), t)).toBe('');
  });

  it('is the recorded text', () => {
    expect(resultEmptyText(step('completed', { result: { text: 'done', eventIds: [4] } }), t)).toBe(
      'done',
    );
  });

  it('says the tool returned nothing for a stored result without text', () => {
    expect(resultEmptyText(step('completed', { result: { eventIds: [4] } }), t)).toBe(
      'stepDetails.noOutput',
    );
  });

  it('is empty for a result without text that no stored event holds', () => {
    expect(resultEmptyText(step('completed', { result: { eventIds: [] } }), t)).toBe('');
  });
});

describe('delegationResultState', () => {
  it('is unknown when the records disagree, whatever the status', () => {
    for (const ambiguity of ['duplicate_call', 'duplicate_result'] as const) {
      expect(delegationResultState(step('completed', { ambiguity, result: {} }))).toBe('unknown');
      expect(delegationResultState(step('failed', { ambiguity }))).toBe('unknown');
    }
  });

  it('is unknown when the status is unknown', () => {
    expect(delegationResultState(step('unknown', { result: {} }))).toBe('unknown');
  });

  it("is the step's own status while it waits, or after it was stopped or failed", () => {
    for (const status of ['cancelled', 'waiting', 'failed'] as const) {
      expect(delegationResultState(step(status))).toBe(status);
      expect(delegationResultState(step(status, { result: { text: 'partial' } }))).toBe(status);
    }
  });

  it('is received when a result was recorded', () => {
    expect(delegationResultState(step('completed', { result: { text: 'done' } }))).toBe('received');
    expect(delegationResultState(step('recorded', { result: {} }))).toBe('received');
  });

  it('is not recorded when no result was', () => {
    for (const status of ['completed', 'recorded', 'not_recorded'] as const) {
      expect(delegationResultState(step(status))).toBe('not_recorded');
    }
  });
});
