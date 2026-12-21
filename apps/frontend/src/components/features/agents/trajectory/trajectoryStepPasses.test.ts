import { describe, expect, it } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import type { TrajectoryStep } from './trajectorySteps';
import {
  attachUsage,
  indexCalls,
  linkDelegations,
  numberSteps,
  settleSteps,
} from './trajectoryStepPasses';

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

/** A step with the fields every step has, and whatever a test sets. */
function step(key: string, over: Partial<TrajectoryStep> = {}): TrajectoryStep {
  return {
    key,
    kind: 'event',
    jobId: 'job-1',
    turnNo: 1,
    attemptId: 1,
    stepNo: 0,
    anchorEventId: 0,
    sourceEvents: [],
    lane: 'other',
    actor: 'runtime',
    label: key,
    detail: '',
    at: null,
    isError: false,
    status: 'recorded',
    truncated: false,
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    ...over,
  };
}

describe('indexCalls', () => {
  it("indexes each call's results, output and records by attempt and call id", () => {
    const events = [
      stored(1, 'tool_use', { id: 't1' }),
      stored(2, 'tool_output', { tool_use_id: 't1', text: 'a' }),
      stored(3, 'tool_output', { tool_use_id: 't1', text: 'b' }),
      stored(4, 'tool_result', { tool_use_id: 't1' }),
      stored(5, 'tool_use', { id: 't1' }),
      stored(6, 'tool_result', { tool_use_id: 't1' }),
      stored(7, 'tool_use', { id: 't1' }, { attempt_id: 2 }),
      stored(8, 'tool_result', { tool_use_id: 't1' }, { job_id: 'job-2' }),
    ];
    const { resultsByCall, callCounts, outputByCall } = indexCalls(events);
    expect([...resultsByCall]).toEqual([
      ['job-1:1:t1', [events[3], events[5]]],
      ['job-2:1:t1', [events[7]]],
    ]);
    expect([...callCounts]).toEqual([
      ['job-1:1:t1', 2],
      ['job-1:2:t1', 1],
    ]);
    expect([...outputByCall]).toEqual([['job-1:1:t1', [events[1], events[2]]]]);
  });

  it('indexes no call or result without an id, but output under the id it names', () => {
    const events = [
      stored(1, 'tool_use', { name: 'Bash' }),
      stored(2, 'tool_result', { content: 'x' }),
      stored(3, 'tool_output', { text: 'x' }),
      stored(4, 'message', { id: 't1', tool_use_id: 't1' }),
    ];
    const { resultsByCall, callCounts, outputByCall } = indexCalls(events);
    expect(resultsByCall.size).toBe(0);
    expect(callCounts.size).toBe(0);
    expect([...outputByCall]).toEqual([['job-1:1:', [events[2]]]]);
  });
});

describe('linkDelegations', () => {
  const call = (id: string, over: Partial<TrajectoryStep> = {}) =>
    step(`tool:job-1:1:${id}`, { kind: 'tool', label: 'Task', ...over });
  const delegated = (id: number, parent: string, over: Partial<AgentThreadEventApi> = {}) =>
    stored(id, 'message', { text: 'sub', parent_tool_use_id: parent }, over);

  it("makes a delegated agent's steps children of the call, and names its messages", () => {
    const task = call('t2');
    const message = step('assistant:job-1:1:msg_sub', {
      kind: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      sourceEvents: [stored(10, 'message', { text: 'own' }), delegated(11, 't2')],
    });
    const read = call('t3', {
      sourceEvents: [stored(12, 'tool_use', { parent_tool_use_id: 't2' })],
    });
    linkDelegations([task, message, read], new Map([[task.key, task]]));
    expect(task.delegatedKeys).toEqual([message.key, read.key]);
    expect(message).toMatchObject({
      delegationParentKey: task.key,
      label: 'Subagent message',
      labelKey: 'subagent',
    });
    expect(read).toMatchObject({ delegationParentKey: task.key, label: 'Task' });
  });

  it('links no runtime record, no step without a delegating call and no step to itself', () => {
    const task = call('t2', {
      sourceEvents: [stored(1, 'tool_use', { parent_tool_use_id: 't2' })],
    });
    const steps = [
      task,
      step('runtime:job-1:1', { diagnostic: true, sourceEvents: [delegated(2, 't2')] }),
      step('event:job-1:1:3', { sourceEvents: [stored(3, 'raw', { parent_tool_use_id: '' })] }),
      step('event:job-1:1:4', { sourceEvents: [delegated(4, 'gone')] }),
      step('event:job-1:2:5', { sourceEvents: [delegated(5, 't2', { attempt_id: 2 })] }),
      step('event:job-1:1:6', { sourceEvents: [stored(6, 'raw', { parent_tool_use_id: 7 })] }),
    ];
    linkDelegations(steps, new Map([[task.key, task]]));
    expect(task.delegatedKeys).toBeUndefined();
    expect(steps.some((linked) => linked.delegationParentKey)).toBe(false);
  });

  it('links nothing whose pairing the records leave unproven', () => {
    const repeated = call('t2', { ambiguity: 'duplicate_call' });
    const fine = call('t4');
    const orphan = step('event:job-1:1:1', { sourceEvents: [delegated(1, 't2')] });
    const unproven = call('t5', {
      ambiguity: 'duplicate_result',
      sourceEvents: [stored(2, 'tool_use', { parent_tool_use_id: 't4' })],
    });
    linkDelegations(
      [repeated, fine, orphan, unproven],
      new Map([
        [repeated.key, repeated],
        [fine.key, fine],
      ]),
    );
    expect(orphan.delegationParentKey).toBeUndefined();
    expect(unproven.delegationParentKey).toBeUndefined();
    expect(fine.delegatedKeys).toBeUndefined();
  });
});

describe('attachUsage', () => {
  const owner = (over: Partial<TrajectoryStep> = {}) =>
    step('assistant:job-1:1:msg_1', {
      kind: 'assistant',
      nativeMessageId: 'msg_1',
      sourceEvents: [stored(1, 'message', { text: 'a', usage_id: 'msg_1' })],
      ...over,
    });
  const usage = (id: number, payload: Record<string, unknown>) =>
    step(`event:job-1:1:${id}`, { sourceEvents: [stored(id, 'usage', payload)] });

  it("moves a message's usage records onto it, last first, and drops their steps", () => {
    const message = owner();
    const first = usage(2, { usage_id: 'msg_1', output_tokens: 1 });
    const second = usage(3, { usage_id: 'msg_1', output_tokens: 2 });
    const steps = [message, first, second];
    attachUsage(steps, new Map([[message.key, message]]));
    expect(steps).toEqual([message]);
    expect(message.sourceEvents.map((event) => event.id)).toEqual([1, 3, 2]);
  });

  it('keeps usage that names no message, an attempt total, or a message it does not own', () => {
    const message = owner();
    const item = owner({ key: 'assistant:job-1:1:item', nativeMessageId: undefined });
    const tool = step('assistant:job-1:1:msg_3', { kind: 'tool' });
    const steps = [
      step('user:job-1'),
      message,
      usage(2, { output_tokens: 1 }),
      usage(3, { usage_id: 'msg_1', usage_scope: 'attempt' }),
      usage(4, { usage_id: 'msg_2' }),
      usage(5, { usage_id: 'item' }),
      usage(6, { usage_id: 'msg_3' }),
      step('event:job-1:1:7', {
        sourceEvents: [stored(7, 'message', {}), stored(8, 'usage', { usage_id: 'msg_1' })],
      }),
    ];
    const kept = [...steps];
    attachUsage(
      steps,
      new Map([
        [message.key, message],
        [item.key, item],
        [tool.key, tool],
      ]),
    );
    expect(steps).toEqual(kept);
    expect(message.sourceEvents).toHaveLength(1);
  });
});

describe('settleSteps', () => {
  const assistant = (over: Partial<TrajectoryStep> = {}) =>
    step('assistant:job-1:1:msg_1', {
      kind: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      blocks: [{ type: 'text', text: 'Done.' }],
      toolKeys: [],
      ...over,
    });

  it('gives every step its stored records back in place of their projections', () => {
    const original = stored(1, 'raw', { protocol: 'codex-app-server' });
    const projected = { ...original, event_type: 'tool_use' };
    const unknown = stored(2, 'message', {});
    const runtime = step('runtime:job-1:1', { diagnostic: true, sourceEvents: [projected] });
    const message = assistant({ sourceEvents: [projected, unknown] });
    settleSteps([runtime, message], new Map([[1, original]]), { isAttemptActive: () => false });
    expect(runtime.sourceEvents[0]).toBe(original);
    expect(message.sourceEvents[0]).toBe(original);
    expect(message.sourceEvents[1]).toBe(unknown);
    expect(runtime.usage).toBeUndefined();
  });

  it('streams a message only while its attempt runs', () => {
    const live = assistant({ streaming: true, attemptId: 2, jobId: 'job-2' });
    const done = assistant({ streaming: true });
    const active = (jobId: string, attemptId: number) => jobId === 'job-2' && attemptId === 2;
    settleSteps([live, done], new Map(), { isAttemptActive: active });
    expect(live.streaming).toBe(true);
    expect(done.streaming).toBe(false);
  });

  it('marks a message with no text and no call as an empty diagnostic', () => {
    const empty = assistant({ blocks: [{ type: 'thinking', text: '  ' }] });
    const calls = assistant({ blocks: [], toolKeys: ['tool:job-1:1:t1'] });
    const writing = assistant({ blocks: [], streaming: true });
    const bare = assistant({ blocks: undefined, toolKeys: undefined });
    settleSteps([empty, calls, writing, bare], new Map(), { isAttemptActive: () => true });
    expect(empty).toMatchObject({
      diagnostic: true,
      label: 'Empty assistant record',
      labelKey: 'emptyAssistant',
    });
    expect(bare.diagnostic).toBe(true);
    expect(calls.diagnostic).toBeUndefined();
    expect(writing.diagnostic).toBeUndefined();
  });

  it('reads the usage of each message, and of no other step', () => {
    const counted = stored(2, 'usage', { usage_id: 'msg_1', output_tokens: 7 });
    const message = assistant({ sourceEvents: [stored(1, 'message', {}), counted] });
    const tool = step('tool:job-1:1:t1', { kind: 'tool', sourceEvents: [counted] });
    const diagnostic = assistant({ diagnostic: true, sourceEvents: [counted] });
    settleSteps([message, tool, diagnostic], new Map(), { isAttemptActive: () => false });
    expect(message.usage?.outputTokens).toBe(7);
    expect(tool.usage).toBeUndefined();
    expect(diagnostic.usage).toBeUndefined();
  });
});

describe('numberSteps', () => {
  it('numbers the steps a reader sees within each turn of each job', () => {
    const steps = [
      step('a1'),
      step('a-log', { diagnostic: true }),
      step('a2'),
      step('b1', { jobId: 'job-2' }),
      step('c1', { turnNo: 2 }),
      step('a3'),
    ];
    numberSteps(steps);
    expect(steps.map((numbered) => numbered.stepNo)).toEqual([1, 0, 2, 1, 1, 3]);
  });

  it("gives a message sent into a turn the number of the agent's last step before it", () => {
    const steer = (key: string, over: Partial<TrajectoryStep> = {}) =>
      step(key, { kind: 'user', steer: { duringStep: null }, ...over });
    const steps = [
      step('prompt', { kind: 'user' }),
      steer('before-any-step'),
      step('call', { kind: 'tool' }),
      step('log', { diagnostic: true }),
      steer('during-call'),
      steer('right-after'),
      step('other-job', { jobId: 'job-2', kind: 'tool' }),
      steer('other-turn', { turnNo: 2 }),
      step('answer', { kind: 'assistant' }),
      steer('after-answer'),
    ];
    numberSteps(steps);
    expect(steps.map(({ stepNo, steer }) => [stepNo, steer?.duringStep])).toEqual([
      [1, undefined],
      [2, null],
      [3, undefined],
      [0, undefined],
      [4, 3],
      [5, 3],
      [1, undefined],
      [1, null],
      [6, undefined],
      [7, 6],
    ]);
  });
});
