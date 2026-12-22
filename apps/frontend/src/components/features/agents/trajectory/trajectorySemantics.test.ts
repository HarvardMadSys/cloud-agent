import { describe, expect, it } from 'vitest';
import { stored } from '@/test/storedEvents';
import { buildTrajectorySteps } from './trajectorySteps';
import { deriveTimeline } from './trajectoryTimeline';
import { toSessionLog } from './trajectory';

const event = (id: number, type: string, payload: Record<string, unknown>) =>
  stored(id, type, payload, { job_id: 'job' });
const input = {
  isAttemptActive: () => false,
  inputs: [{ jobId: 'job', turnNo: 1, text: 'Inspect the repo', at: null }],
};

// DSH's business records: one model message can hold several tool-call blocks.
describe('trajectory conversation semantics', () => {
  it('keeps a pure tool-calling message as one Assistant owning multiple Tools', () => {
    const events = [
      event(1, 'tool_use', {
        usage_id: 'model-message',
        id: 'read',
        name: 'Read',
        input: 'README.md',
        usage: { output_tokens: 10 },
      }),
      event(2, 'tool_use', {
        usage_id: 'model-message',
        id: 'list',
        name: 'Bash',
        input: 'ls',
        usage: { output_tokens: 10 },
      }),
      event(3, 'tool_result', { tool_use_id: 'list', content: 'README.md' }),
      event(4, 'tool_result', { tool_use_id: 'read', content: 'Project documentation' }),
      event(5, 'usage', { usage_id: 'model-message', usage: { output_tokens: 20 } }),
      event(6, 'message', { usage_id: 'answer', text: 'Here is the summary' }),
    ];
    const steps = buildTrajectorySteps(events, input);
    expect(steps.map((step) => step.actor)).toEqual([
      'user',
      'assistant',
      'tool',
      'tool',
      'assistant',
    ]);
    const [, assistant, read, list] = steps;
    expect(assistant.nativeMessageId).toBe('model-message');
    expect(assistant.blocks).toEqual([]);
    expect(assistant.toolKeys).toEqual([read.key, list.key]);
    expect(read.parentKey).toBe(assistant.key);
    expect(list.parentKey).toBe(assistant.key);
    expect(read.result?.text).toBe('Project documentation');
    expect(list.result?.text).toBe('README.md');
    expect(assistant.sourceEvents.map((source) => source.id)).toEqual([1, 2, 5]);
    expect(assistant.usage?.outputTokens).toBe(20);
    expect(
      deriveTimeline(steps, 'steps').spans.filter((span) => span.lane === 'model'),
    ).toHaveLength(2);
    expect(
      toSessionLog(events)
        .split('\n')
        .map((line) => JSON.parse(line)),
    ).toEqual(events);
  });

  it('puts recorded Context and System on Other, under their own badges, and keeps accounting and runtime configuration in logs', () => {
    const events = [
      event(1, 'system', { text: 'You are a coding assistant' }),
      event(2, 'context', { text: 'Repository instructions', source: { kind: 'repository' } }),
      event(3, 'lifecycle', { phase: 'init', harness: { tools: ['Read'] } }),
      event(4, 'usage', { input_tokens: 100, output_tokens: 20 }),
      event(5, 'message', { text: 'Done', usage_id: 'm', usage: { output_tokens: 20 } }),
      event(6, 'usage', { usage_id: 'm', usage_scope: 'attempt', usage: { output_tokens: 900 } }),
      event(7, 'usage', { usage_id: 'missing-message', usage: { output_tokens: 50 } }),
    ];
    const steps = buildTrajectorySteps(events);
    const visible = steps.filter((step) => !step.diagnostic);
    expect(visible.map((step) => step.actor)).toEqual(['system', 'context', 'assistant']);
    expect(visible.map((step) => step.lane)).toEqual(['other', 'other', 'model']);
    expect(visible[2].usage?.outputTokens).toBe(20);
    const logs = steps.filter((step) => step.diagnostic);
    expect(logs.every((step) => step.actor === 'runtime' && step.stepNo === 0)).toBe(true);
    expect(logs.flatMap((step) => step.sourceEvents.map((source) => source.id))).toEqual([
      3, 4, 6, 7,
    ]);
    expect(logs[0].harness?.tools).toEqual(['Read']);
    expect(
      new Set(steps.flatMap((step) => step.sourceEvents.map((source) => source.id))).size,
    ).toBe(events.length);
  });
});
