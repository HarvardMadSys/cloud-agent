import { describe, expect, it } from 'vitest';

import { translate, type Translator } from '@/lib/i18n/translate';
import type { ToolUseEvent } from '../../types';
import { failedSteps } from './rowOutcome';
import { readStep } from './stepReading';
import type { StepChatRow } from './types';

const t: Translator = (key, vars) => translate('en', key, vars);

const call = (change: Partial<ToolUseEvent> = {}): ToolUseEvent => ({
  kind: 'tool_use',
  tool: 'Bash',
  detail: 'npm run dev',
  input: { command: 'npm run dev' },
  resultState: 'received',
  output: [''],
  ...change,
});

const row = (...events: ToolUseEvent[]): StepChatRow => ({
  kind: 'step',
  key: 'job:1',
  anchors: ['job:1'],
  calls: events.map((event, index) => ({ event, blockKey: `job:${index}` })),
});

describe('what a stretch counts as failed', () => {
  it.each<[string, Partial<ToolUseEvent>, number]>([
    ['a call that worked', {}, 0],
    ['a failed call', { resultState: 'failed', outputIsError: true }, 1],
    ['a background command that failed later', { backgroundEnd: 'failed' }, 1],
    ['a background command that was stopped', { backgroundEnd: 'stopped' }, 0],
  ])('agrees with the red of the row: %s', (_name, change, failed) => {
    const event = call(change);
    expect(failedSteps(row(event))).toBe(failed);
    expect(readStep([event], t).failed).toBe(failed > 0);
  });
});
