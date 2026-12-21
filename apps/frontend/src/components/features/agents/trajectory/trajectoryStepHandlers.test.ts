import { describe, expect, it } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { asRecord } from './payload';
import type { StoredEvent, TurnContext } from './trajectorySteps';
import { addEvent, createStepBuild, pushUser, type StepBuild } from './trajectoryStepHandlers';
import { indexCalls } from './trajectoryStepPasses';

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

const idle: TurnContext = { isAttemptActive: () => false };
const running: TurnContext = { isAttemptActive: () => true };

/** A build over the given records, with each of them added in order. */
function built(events: StoredEvent[], context = idle): StepBuild {
  const build = createStepBuild(context, indexCalls(events));
  for (const event of events) addEvent(build, event, asRecord(event.payload), undefined);
  return build;
}

const keys = (build: StepBuild) => build.steps.map((step) => step.key);
const sources = (build: StepBuild) =>
  build.steps.map((step) => step.sourceEvents.map((event) => event.id));

describe('createStepBuild', () => {
  it('starts with no step, and answers kept in the same map as every step', () => {
    const calls = indexCalls([]);
    const build = createStepBuild(idle, calls);
    expect(build).toMatchObject({ context: idle, calls, steps: [] });
    expect(build.byKey.size).toBe(0);
    expect(build.toolStepByKey.size).toBe(0);
    addEvent(
      build,
      stored(1, 'message', { text: 'a', preview_id: 'p', stream_state: 'delta' }),
      {
        text: 'a',
        preview_id: 'p',
        stream_state: 'delta',
      },
      undefined,
    );
    expect([...build.byKey.keys()]).toEqual(['preview:job-1:1:p']);
  });
});

describe('pushUser', () => {
  it("adds a turn's user step once, and joins later records to it", () => {
    const build = createStepBuild(idle, indexCalls([]));
    const step = pushUser(build, 'job-1', 1, 'Fix it', null);
    const input = stored(1, 'input', { text: 'Fix it' });
    expect(pushUser(build, 'job-1', 1, 'other', null, input)).toBe(step);
    expect(pushUser(build, 'job-1', 1, 'other', null)).toBe(step);
    expect(build.steps).toEqual([step]);
    expect(build.byKey.get('user:job-1')).toBe(step);
    expect(step).toMatchObject({ inputText: 'Fix it', sourceEvents: [input] });
  });

  it("keys a job's own prompt by its attempt", () => {
    const build = createStepBuild(idle, indexCalls([]));
    const step = pushUser(build, '', 1, 'Fix it', null, stored(1, 'input', {}, { attempt_id: 3 }));
    expect(step.key).toBe('user:attempt:3');
  });
});

describe('addEvent: prompts', () => {
  it('takes the text of a prompt the context does not give', () => {
    const build = built([stored(1, 'input', { text: 'Fix it', truncated: true })]);
    expect(build.steps[0]).toMatchObject({
      key: 'user:job-1',
      inputText: 'Fix it',
      detail: 'Fix it',
      truncated: true,
    });
  });

  it('keeps the text the context gives, and joins the record to its step', () => {
    const build = createStepBuild(idle, indexCalls([]));
    const input = { jobId: 'job-1', turnNo: 1, text: 'Fix the build', at: null };
    pushUser(build, input.jobId, input.turnNo, input.text, input.at);
    const record = stored(1, 'input', { text: 'Fix it' });
    addEvent(build, record, asRecord(record.payload), input);
    expect(build.steps).toHaveLength(1);
    expect(build.steps[0]).toMatchObject({
      inputText: 'Fix the build',
      detail: 'Fix the build',
      sourceEvents: [record],
      truncated: false,
    });
  });

  it("skips a subagent's prompt, which is its delegating call's input", () => {
    const build = built([
      stored(1, 'input', { text: 'Find it', parent_tool_use_id: 't2' }),
      stored(2, 'input', { text: 'Find it', agent_thread_id: 'th' }),
    ]);
    expect(build.steps).toEqual([]);
  });
});

describe('addEvent: answers streamed in pieces', () => {
  const piece = (id: number, previewId: string, text: string, stream_state = 'delta') =>
    stored(id, 'message', { text, preview_id: previewId, stream_state });

  it('grows one step per answer under its preview key, and starts it over on a reset', () => {
    const build = built([piece(1, 'p1', 'The '), piece(2, 'p1', 'fix'), piece(3, 'p2', 'Other')]);
    expect(keys(build)).toEqual(['preview:job-1:1:p1', 'preview:job-1:1:p2']);
    expect(build.byKey.has('assistant:job-1:1:event:1')).toBe(false);
    expect(build.steps[0]).toMatchObject({
      detail: 'The fix',
      sourceEvents: [piece(1, 'p1', 'The '), piece(2, 'p1', 'fix')],
    });
    const reset = built([piece(1, 'p1', 'The '), piece(2, 'p1', 'A fix', 'reset')]);
    expect(reset.steps[0].detail).toBe('A fix');
  });

  it('puts the complete message where its answer was written, with the pieces before it', () => {
    const build = built([
      piece(1, 'p1', 'The fix'),
      stored(2, 'tool_use', { id: 't1', name: 'Edit' }),
      stored(3, 'message', { text: 'The fix.', preview_id: 'p1', usage_id: 'msg_1' }),
      piece(4, 'p1', '.'),
    ]);
    expect(keys(build)).toEqual(['assistant:job-1:1:msg_1', 'tool:job-1:1:t1']);
    expect(sources(build)).toEqual([[1, 3, 4], [2]]);
    expect(build.steps[0]).toMatchObject({ detail: 'The fix.', status: 'completed' });
    expect(build.byKey.has('preview:job-1:1:p1')).toBe(false);
  });

  it('joins a complete answer to the message step it belongs to, pieces first', () => {
    const build = built([
      stored(1, 'thinking', { text: 'Next', usage_id: 'msg_1' }),
      piece(2, 'p1', 'Running'),
      stored(3, 'message', { text: 'Running tests.', preview_id: 'p1', usage_id: 'msg_1' }),
    ]);
    expect(keys(build)).toEqual(['assistant:job-1:1:msg_1']);
    expect(sources(build)).toEqual([[1, 2, 3]]);
  });

  it('reads a message whose answer had no pieces, and a thinking record, as messages', () => {
    const build = built([
      stored(1, 'message', { text: 'Done.', preview_id: 'p3' }),
      stored(2, 'thinking', { text: 'hm', preview_id: 'p4', stream_state: 'delta' }),
    ]);
    expect(keys(build)).toEqual(['assistant:job-1:1:event:1', 'assistant:job-1:1:event:2']);
  });
});

describe('addEvent: native messages', () => {
  const native = (id: number, event_type: string, payload: Record<string, unknown>) =>
    stored(id, event_type, { native_item_id: 'item', ...payload });

  it('keeps one block per type and channel of a native item, extended by its deltas', () => {
    const build = built([
      native(1, 'thinking', { text: '', stream_state: 'started' }),
      native(2, 'thinking', { text: 'Check', stream_state: 'delta' }),
      native(3, 'thinking', { text: 'raw', stream_state: 'delta', stream_channel: 'reasoning' }),
      native(4, 'thinking', { text: ' first', stream_state: 'delta' }),
    ]);
    expect(build.steps[0]).toMatchObject({
      label: 'Thinking',
      status: 'recorded',
      streaming: true,
      detail: 'Check first',
      blocks: [
        { type: 'thinking', text: 'raw', channel: 'reasoning' },
        { type: 'thinking', text: 'Check first', channel: 'summary' },
      ],
    });
  });

  it('waits on a streamed native message only while its attempt runs', () => {
    const records = [
      native(1, 'message', { text: 'Almost', stream_state: 'delta' }),
      native(2, 'message', { text: ' done', stream_state: 'delta' }),
    ];
    expect(built(records, running).steps[0]).toMatchObject({
      status: 'waiting',
      detail: 'Almost done',
    });
    expect(built(records).steps[0].status).toBe('recorded');
  });

  it("replaces a native item's snapshot, and reads a settled one as recorded or completed", () => {
    const thinking = built([
      native(1, 'thinking', { text: 'Plan A', truncated: true }),
      native(2, 'thinking', { text: 'Plan B' }),
    ]);
    expect(thinking.steps[0]).toMatchObject({
      status: 'recorded',
      streaming: false,
      truncated: true,
      blocks: [{ type: 'thinking', text: 'Plan B', channel: 'summary' }],
    });
    const answered = built([
      native(1, 'thinking', { text: 'Plan', stream_state: 'delta' }),
      native(2, 'message', { text: 'Done.' }),
    ]);
    expect(answered.steps[0]).toMatchObject({
      status: 'completed',
      label: 'Assistant message',
      labelKey: 'assistant',
      streaming: false,
    });
  });

  it('appends the blocks of a message without a native item, in order', () => {
    const build = built([
      stored(1, 'message', { text: 'First', usage_id: 'msg_1' }),
      stored(2, 'thinking', { text: 'then', usage_id: 'msg_1' }),
      stored(3, 'message', { text: 'Second', usage_id: 'msg_1', truncation_notice: 'cut' }),
    ]);
    expect(build.steps[0]).toMatchObject({
      detail: 'First Second',
      status: 'completed',
      truncated: true,
      blocks: [
        { type: 'text', text: 'First' },
        { type: 'thinking', text: 'then' },
        { type: 'text', text: 'Second' },
      ],
    });
    const thinking = built([
      stored(1, 'thinking', { text: 'one', usage_id: 'msg_1' }),
      stored(2, 'thinking', { text: 'two', usage_id: 'msg_1' }),
    ]);
    expect(thinking.steps[0]).toMatchObject({ detail: 'two', status: 'recorded' });
  });
});

describe('addEvent: calls', () => {
  it('puts a call under the message that issued it, adding that message when it has none yet', () => {
    const call = stored(1, 'tool_use', { id: 't1', name: 'Bash', usage_id: 'msg_1' });
    const build = built([
      call,
      stored(2, 'tool_use', { id: 't2', name: 'Read', usage_id: 'msg_1' }),
    ]);
    expect(keys(build)).toEqual(['assistant:job-1:1:msg_1', 'tool:job-1:1:t1', 'tool:job-1:1:t2']);
    const [message, first, second] = build.steps;
    expect(message.toolKeys).toEqual([first.key, second.key]);
    expect(message.sourceEvents.map((event) => event.id)).toEqual([1, 2]);
    expect(first.parentKey).toBe(message.key);
    expect(second.parentKey).toBe(message.key);
    expect(build.toolStepByKey.get(first.key)).toBe(first);
  });

  it('keeps a call with no recorded message on its own', () => {
    const build = built([stored(1, 'tool_use', { id: 't1', name: 'Bash' })]);
    expect(keys(build)).toEqual(['tool:job-1:1:t1']);
    expect(build.steps[0].parentKey).toBeUndefined();
  });

  it('joins a repeated call id to the first call and marks the pairing unproven', () => {
    const build = built([
      stored(1, 'tool_use', { id: 't1', name: 'Bash' }),
      stored(2, 'tool_use', { id: 't1', name: 'Bash', usage_id: 'msg_1' }),
      stored(3, 'tool_use', { id: 't1', name: 'Bash' }, { attempt_id: 2 }),
    ]);
    expect(keys(build)).toEqual(['tool:job-1:1:t1', 'tool:job-1:2:t1']);
    expect(sources(build)).toEqual([[1, 2], [3]]);
    expect(build.steps[0].ambiguity).toBe('duplicate_call');
    expect(build.steps[1]).not.toHaveProperty('ambiguity');
  });

  it("lets a call's step read its result, and keeps a result with no call as a step", () => {
    const build = built([
      stored(1, 'tool_use', { id: 't1', name: 'Bash' }),
      stored(2, 'tool_result', { tool_use_id: 't1', content: 'ok' }),
      stored(3, 'tool_result', { tool_use_id: 'gone', content: 'late' }),
      stored(4, 'tool_result', { content: 'nameless' }),
    ]);
    expect(keys(build)).toEqual([
      'tool:job-1:1:t1',
      'tool-result:job-1:1:3',
      'tool-result:job-1:1:4',
    ]);
    expect(sources(build)).toEqual([[1, 2], [3], [4]]);
    expect(build.byKey.has('tool-result:job-1:1:3')).toBe(false);
  });

  it("lets a call's step read its output, and logs output with no call as a runtime record", () => {
    const build = built([
      stored(1, 'tool_use', { id: 'c1', name: 'commandExecution' }),
      stored(2, 'tool_output', { tool_use_id: 'c1', text: 'ok' }),
      stored(3, 'tool_output', { tool_use_id: 'c9', text: 'stray' }),
    ]);
    expect(keys(build)).toEqual(['tool:job-1:1:c1', 'runtime:job-1:1']);
    expect(sources(build)).toEqual([[1, 2], [3]]);
  });
});

describe('addEvent: messages sent into the turn', () => {
  it('gives each a user step of its own, where the turn took it', () => {
    const build = built([
      stored(1, 'tool_use', { id: 'c1', name: 'Bash' }),
      stored(2, 'user_message', { text: 'Also run lint', pending_message_id: 'apmsg_1' }),
      stored(3, 'message', { text: 'Running lint too.' }),
      stored(4, 'user_message', { text: 'And the docs' }, { attempt_id: 2 }),
    ]);
    expect(keys(build)).toEqual([
      'tool:job-1:1:c1',
      'steer:job-1:1:2',
      'assistant:job-1:1:event:3',
      'steer:job-1:2:4',
    ]);
    expect(sources(build)).toEqual([[1], [2], [3], [4]]);
    expect(build.steps[1]).toMatchObject({
      kind: 'user',
      actor: 'user',
      labelKey: 'steer',
      inputText: 'Also run lint',
      steer: { duringStep: null },
    });
    expect(build.byKey.get('steer:job-1:2:4')).toBe(build.steps[3]);
  });
});

describe('addEvent: other records', () => {
  const progress = (id: number, attempt_id = 1, truncated = false) =>
    stored(
      id,
      'raw',
      {
        protocol: 'codex-app-server',
        notification: { method: 'turn/started', params: {} },
        ...(truncated ? { truncated } : {}),
      },
      { attempt_id },
    );

  it("keeps an attempt's runtime records in one log step, counting them", () => {
    const build = built([progress(1), progress(2, 1, true), progress(3, 2), progress(4)]);
    expect(keys(build)).toEqual(['runtime:job-1:1', 'runtime:job-1:2']);
    expect(build.steps[0]).toMatchObject({ detail: '3 runtime records', truncated: true });
    expect(build.steps[1]).toMatchObject({ detail: '1 runtime record', truncated: false });
    expect(build.byKey.get('runtime:job-1:2')).toBe(build.steps[1]);
  });

  it('gives any other record a step of its own, whatever its type is named', () => {
    const types = ['usage', 'lifecycle', 'error', 'diff', 'constructor', 'toString', '__proto__'];
    const build = built(types.map((type, index) => stored(index + 1, type, { text: type })));
    expect(build.steps.map((step) => [step.key, step.kind, step.label])).toEqual(
      types.map((type, index) => [`event:job-1:1:${index + 1}`, 'event', type]),
    );
    expect(build.byKey.get('event:job-1:1:5')).toBe(build.steps[4]);
  });
});

describe("addEvent: the host's count of failed calls", () => {
  const count = (id: number, detail = '2 tool calls failed', attempt_id = 1) =>
    stored(id, 'error', { detail, first: 'exit 1' }, { attempt_id });
  /** A context whose rows say every attempt of job-1 ended as `outcome`. */
  const ended = (outcome: ReturnType<NonNullable<TurnContext['attemptOutcome']>>) => ({
    isAttemptActive: () => false,
    attemptOutcome: (jobId: string) => (jobId === 'job-1' ? outcome : null),
  });

  it('ends a completed run with its outcome and the errors it recovered from', () => {
    const [step] = built([count(7)], ended('completed')).steps;
    expect(step).toMatchObject({
      key: 'event:job-1:1:7',
      kind: 'event',
      lane: 'other',
      actor: 'runtime',
      label: 'Completed',
      labelKey: 'runCompleted',
      detail: '2 recovered tool errors',
      status: 'completed',
      isError: false,
      runOutcome: { outcome: 'completed', toolErrors: 2 },
    });
    // A step the list shows and counts, as the record was before.
    expect(step.diagnostic).toBeUndefined();
    expect(step.sourceEvents.map((event) => event.id)).toEqual([7]);
  });

  it('keeps a failed run a failure, and a stop a cancellation', () => {
    expect(built([count(7, '1 tool call failed')], ended('failed')).steps[0]).toMatchObject({
      label: 'Failed',
      labelKey: 'runFailed',
      detail: '1 tool call failed',
      status: 'failed',
      isError: true,
    });
    expect(built([count(7)], ended('stopped')).steps[0]).toMatchObject({
      label: 'Stopped by you',
      labelKey: 'runStopped',
      detail: '2 tool calls failed',
      status: 'cancelled',
      isError: false,
    });
    expect(built([count(7)], ended('cancelled')).steps[0]).toMatchObject({
      label: 'Cancelled',
      labelKey: 'runCancelled',
      status: 'cancelled',
      isError: false,
    });
  });

  it('counts the failed calls without a failure while no row says how the run ended', () => {
    for (const context of [idle, ended(null)]) {
      expect(built([count(7, '3 tool call(s) failed')], context).steps[0]).toMatchObject({
        label: 'Tool errors',
        labelKey: 'toolErrors',
        detail: '3 tool calls failed',
        status: 'recorded',
        isError: false,
        runOutcome: { outcome: null, toolErrors: 3 },
      });
    }
  });

  it("reads each attempt's outcome, and a count stored as text", () => {
    const asked: Array<[string, number]> = [];
    const context: TurnContext = {
      isAttemptActive: () => false,
      attemptOutcome: (jobId, attemptId) => {
        asked.push([jobId, attemptId]);
        return attemptId === 2 ? 'completed' : null;
      },
    };
    const build = built(
      [
        count(3, '1 tool call failed', 1),
        stored(9, 'error', { text: '2 tool calls failed' }, { attempt_id: 2 }),
      ],
      context,
    );
    expect(build.steps.map((step) => [step.label, step.detail])).toEqual([
      ['Tool errors', '1 tool call failed'],
      ['Completed', '2 recovered tool errors'],
    ]);
    expect(asked).toEqual([
      ['job-1', 1],
      ['job-1', 2],
    ]);
  });

  it('leaves any other error a failed step of its own, whatever the run ended as', () => {
    const build = built(
      [
        stored(1, 'error', { detail: 'agent reported an error: overloaded' }),
        stored(2, 'error', { text: 'Host failed' }),
      ],
      ended('completed'),
    );
    expect(build.steps.map((step) => [step.label, step.status, step.isError])).toEqual([
      ['error', 'failed', true],
      ['error', 'failed', true],
    ]);
    expect(build.steps.every((step) => step.runOutcome === undefined)).toBe(true);
  });
});
