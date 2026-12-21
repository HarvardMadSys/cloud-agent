import { describe, expect, it, vi } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { preview } from './trajectory';
import {
  assistantStep,
  eventStep,
  orphanResultStep,
  readRecord,
  steerStep,
  toolStep,
  userStep,
} from './trajectoryStepBuilders';
import type { CallIndex } from './trajectoryStepPasses';

const AT = '2026-08-19T10:00:00.000Z';
const LATER = '2026-08-19T10:00:03.000Z';
const NO_TIMING = { source: null, startedAt: null, finishedAt: null, durationMs: null };

function stored(
  id: number,
  event_type: string,
  payload: Record<string, unknown>,
  over: Partial<AgentThreadEventApi> = {},
): AgentThreadEventApi {
  return {
    id,
    job_id: 'job-1',
    turn_no: 2,
    attempt_id: 1,
    seq: id,
    event_type,
    payload,
    created_at: AT,
    ...over,
  };
}

function codex(id: number, method: string, params: Record<string, unknown>) {
  return stored(id, 'raw', { protocol: 'codex-app-server', notification: { method, params } });
}

const idle = { isAttemptActive: () => false };
const running = { isAttemptActive: () => true };

function index(over: Partial<CallIndex> = {}): CallIndex {
  return { resultsByCall: new Map(), callCounts: new Map(), outputByCall: new Map(), ...over };
}

describe('userStep', () => {
  it("makes a prompt's step from its input record", () => {
    const input = stored(4, 'input', { text: 'Fix it' }, { attempt_id: 3 });
    expect(userStep('user:job-1', 'job-1', 2, 'Fix it', AT, input)).toEqual({
      key: 'user:job-1',
      kind: 'user',
      jobId: 'job-1',
      turnNo: 2,
      attemptId: 3,
      stepNo: 0,
      anchorEventId: 4,
      sourceEvents: [input],
      lane: 'input',
      actor: 'user',
      label: 'User message',
      labelKey: 'user',
      detail: 'Fix it',
      inputText: 'Fix it',
      at: AT,
      isError: false,
      status: 'recorded',
      truncated: false,
      timing: NO_TIMING,
    });
  });

  it('makes a prompt the context knows before any record of it', () => {
    const text = `Fix   the\nbuild ${'x'.repeat(200)}`;
    const step = userStep('user:job-2', 'job-2', 3, text, null);
    expect(step).toMatchObject({ attemptId: 0, anchorEventId: 0, sourceEvents: [], at: null });
    expect(step.inputText).toBe(text);
    expect(step.detail).toBe(preview(text));
  });
});

describe('steerStep', () => {
  it('makes a user step of a message sent into the turn, keyed by its record', () => {
    const payload = { text: 'Also   run\nlint', pending_message_id: 'apmsg_1', truncated: true };
    const record = stored(9, 'user_message', payload, { attempt_id: 3 });
    expect(steerStep(record, payload)).toEqual({
      key: 'steer:job-1:3:9',
      kind: 'user',
      jobId: 'job-1',
      turnNo: 2,
      attemptId: 3,
      stepNo: 0,
      anchorEventId: 9,
      sourceEvents: [record],
      lane: 'input',
      actor: 'user',
      label: 'Steer message',
      labelKey: 'steer',
      detail: 'Also run lint',
      inputText: 'Also   run\nlint',
      at: AT,
      isError: false,
      status: 'recorded',
      truncated: true,
      timing: NO_TIMING,
      steer: { duringStep: null },
    });
  });
});

describe('assistantStep', () => {
  it('makes a native message step keyed by its usage id', () => {
    const message = stored(5, 'message', { text: 'Done.', usage_id: 'msg_1' });
    expect(assistantStep(message, 'msg_1', idle)).toEqual({
      key: 'assistant:job-1:1:msg_1',
      kind: 'assistant',
      jobId: 'job-1',
      turnNo: 2,
      attemptId: 1,
      stepNo: 0,
      anchorEventId: 5,
      sourceEvents: [message],
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      detail: 'Done.',
      at: AT,
      isError: false,
      status: 'completed',
      truncated: false,
      timing: NO_TIMING,
      nativeMessageId: 'msg_1',
      blocks: [{ type: 'text', text: 'Done.' }],
      toolKeys: [],
    });
  });

  it('names a thinking record as such and claims nothing about it', () => {
    const step = assistantStep(stored(5, 'thinking', { text: 'weighing' }), '', idle);
    expect(step).toMatchObject({
      key: 'assistant:job-1:1:event:5',
      label: 'Thinking',
      labelKey: 'thinking',
      status: 'recorded',
      blocks: [{ type: 'thinking', text: 'weighing' }],
    });
    expect(step.nativeMessageId).toBeUndefined();
    expect(step.nativeItemId).toBeUndefined();
  });

  it('keys a native item by its item id, which a usage id does not replace', () => {
    const item = stored(5, 'message', { text: 'a', native_item_id: 'item_1', usage_id: 'msg_1' });
    const step = assistantStep(item, 'msg_1', idle);
    expect(step.nativeItemId).toBe('item_1');
    expect(step.nativeMessageId).toBeUndefined();
    expect(Object.keys(step).slice(-3)).toEqual(['nativeItemId', 'blocks', 'toolKeys']);
  });

  it('waits on a streamed record only while its attempt runs', () => {
    const isAttemptActive = vi.fn(() => true);
    const piece = stored(5, 'message', { text: 'Wri', stream_state: 'delta' }, { job_id: 'j' });
    const live = assistantStep(piece, '', { isAttemptActive });
    expect(isAttemptActive).toHaveBeenCalledWith('j', 1);
    expect(live).toMatchObject({
      status: 'waiting',
      streaming: true,
      blocks: [{ type: 'text', text: 'Wri', channel: 'summary' }],
    });
    expect(assistantStep(piece, '', idle).status).toBe('recorded');
    const reasoning = stored(6, 'thinking', {
      text: 'r',
      stream_state: 'started',
      stream_channel: 'reasoning',
    });
    expect(assistantStep(reasoning, '', running).blocks).toEqual([
      { type: 'thinking', text: 'r', channel: 'reasoning' },
    ]);
  });

  it("makes an empty message for a call's owner that has no record of its own yet", () => {
    const call = stored(5, 'tool_use', { id: 't1', usage_id: 'msg_1' }, { created_at: null });
    expect(assistantStep(call, 'msg_1', idle)).toMatchObject({
      key: 'assistant:job-1:1:msg_1',
      label: 'Assistant message',
      detail: '',
      at: null,
      status: 'recorded',
      blocks: [],
      toolKeys: [],
    });
  });

  it('carries the truncation mark', () => {
    const cut = stored(5, 'message', { text: 'a', truncation_notice: 'cut' });
    expect(assistantStep(cut, '', idle).truncated).toBe(true);
  });
});

describe('toolStep', () => {
  const call = stored(5, 'tool_use', { id: 't1', name: 'Bash', input: { command: 'ls' } });
  const output = (id: number, text: string) =>
    stored(id, 'tool_output', { tool_use_id: 't1', text });
  const result = (id: number, payload: Record<string, unknown> = {}) =>
    stored(
      id,
      'tool_result',
      { tool_use_id: 't1', content: 'README.md', ...payload },
      {
        created_at: LATER,
      },
    );

  it('makes a call step with its output and result, in that order', () => {
    const answer = result(9);
    const pieces = [output(6, 'READ'), output(7, 'ME')];
    const calls = index({
      resultsByCall: new Map([['job-1:1:t1', [answer]]]),
      outputByCall: new Map([['job-1:1:t1', pieces]]),
      callCounts: new Map([['job-1:1:t1', 1]]),
    });
    const step = toolStep(call, calls, idle);
    expect(step).toEqual({
      key: 'tool:job-1:1:t1',
      kind: 'tool',
      jobId: 'job-1',
      turnNo: 2,
      attemptId: 1,
      stepNo: 0,
      anchorEventId: 5,
      sourceEvents: [call, ...pieces, answer],
      lane: 'tools',
      actor: 'tool',
      label: 'Bash',
      detail: '{"command":"ls"}',
      at: AT,
      isError: false,
      status: 'completed',
      truncated: false,
      timing: { source: 'session_timestamps', startedAt: AT, finishedAt: LATER, durationMs: 3000 },
      callId: 't1',
      toolName: 'Bash',
      payloadValue: { command: 'ls' },
      result: { text: 'README.md', isError: false, exitCode: null, eventIds: [9] },
      outputPreview: 'README',
    });
    expect(Object.keys(step).slice(-5)).toEqual([
      'callId',
      'toolName',
      'payloadValue',
      'result',
      'outputPreview',
    ]);
  });

  it('names a Codex command Shell, a call by its tool, and an unnamed call by neither', () => {
    const named = (payload: Record<string, unknown>) =>
      toolStep(stored(5, 'tool_use', payload), index(), idle);
    expect(named({ name: 'commandExecution' })).toMatchObject({
      label: 'Shell',
      labelKey: 'shell',
      toolName: 'commandExecution',
    });
    expect(named({ tool: 'grep' })).toMatchObject({ label: 'grep', toolName: 'grep' });
    expect(named({ tool: 'grep' }).labelKey).toBeUndefined();
    const unnamed = named({});
    expect(unnamed).toMatchObject({ label: 'tool', labelKey: 'unnamedTool', callId: '' });
    expect(unnamed.toolName).toBeUndefined();
    expect(unnamed.key).toBe('tool:job-1:1:event:5');
  });

  it('shows the arguments, else a recorded preview of them, else the text', () => {
    const shown = (payload: Record<string, unknown>) =>
      toolStep(stored(5, 'tool_use', { name: 'Bash', ...payload }), index(), idle);
    const falsy = shown({ input: 0, detail: 'not this' });
    expect(falsy).toMatchObject({ detail: '0', payloadValue: 0 });
    expect(falsy.payloadPreview).toBeUndefined();
    const long = 'x'.repeat(300);
    const previewed = shown({ detail: long, text: 'not this' });
    expect(previewed.detail).toBe(preview(long));
    expect(previewed.payloadPreview).toBe(preview(long, 200));
    expect(previewed).not.toHaveProperty('payloadValue');
    const text = shown({ text: 'ran ls' });
    expect(text.detail).toBe('ran ls');
    expect(text).not.toHaveProperty('payloadPreview');
  });

  it('keeps the MCP server a call names, but not an empty one', () => {
    const server = (mcp_server: unknown) =>
      toolStep(stored(5, 'tool_use', { name: 'search', mcp_server }), index(), idle).mcpServer;
    expect(server('docs')).toBe('docs');
    expect(server('')).toBeUndefined();
    expect(server(7)).toBeUndefined();
  });

  it('waits for a result only while its attempt runs', () => {
    expect(toolStep(call, index(), running).status).toBe('waiting');
    const step = toolStep(call, index(), idle);
    expect(step.status).toBe('not_recorded');
    expect(step.timing).toEqual({ ...NO_TIMING, startedAt: AT });
    expect(step).not.toHaveProperty('result');
  });

  it('claims no status or duration when the call id was stored twice', () => {
    const calls = index({
      resultsByCall: new Map([['job-1:1:t1', [result(9)]]]),
      callCounts: new Map([['job-1:1:t1', 2]]),
    });
    const step = toolStep(call, calls, idle);
    expect(step).toMatchObject({
      status: 'unknown',
      ambiguity: 'duplicate_call',
      timing: { ...NO_TIMING, startedAt: AT },
    });
    expect(step.result?.eventIds).toEqual([9]);
  });

  it('claims no status or duration when the call was answered twice', () => {
    const answers = [result(8), result(9, { is_error: true, truncated: true })];
    const step = toolStep(call, index({ resultsByCall: new Map([['job-1:1:t1', answers]]) }), idle);
    expect(step).toMatchObject({
      status: 'unknown',
      ambiguity: 'duplicate_result',
      isError: true,
      truncated: true,
      result: { text: 'README.md', isError: true, eventIds: [8, 9] },
    });
    const both = index({
      resultsByCall: new Map([['job-1:1:t1', answers]]),
      callCounts: new Map([['job-1:1:t1', 3]]),
    });
    expect(toolStep(call, both, idle).ambiguity).toBe('duplicate_result');
  });

  it('reads no time for a call stored without one', () => {
    const untimed = stored(5, 'tool_use', { id: 't1', name: 'Bash' }, { created_at: null });
    const repeated = index({ callCounts: new Map([['job-1:1:t1', 2]]) });
    expect(toolStep(untimed, repeated, idle)).toMatchObject({ at: null, timing: NO_TIMING });
  });

  it('never reads a call with no id as repeated', () => {
    const anonymous = stored(5, 'tool_use', { name: 'Bash' });
    const calls = index({ callCounts: new Map([['job-1:1:', 2]]) });
    expect(toolStep(anonymous, calls, idle)).not.toHaveProperty('ambiguity');
  });

  it("reads a call's own error, truncation, native status and output", () => {
    const completion = stored(5, 'tool_use', {
      id: 's1',
      name: 'spawn_agent',
      input: {},
      output: '{"status":"completed"}',
      is_error: true,
      truncated: true,
      native_tool_status: 'failed',
      native_tool_completion_only: true,
    });
    expect(toolStep(completion, index(), running)).toMatchObject({
      status: 'failed',
      isError: true,
      truncated: true,
      timing: NO_TIMING,
      result: { text: '{"status":"completed"}', isError: true, eventIds: [5] },
    });
    const statusOnly = stored(5, 'tool_use', { id: 'p1', native_tool_status: 'completed' });
    expect(toolStep(statusOnly, index(), idle)).not.toHaveProperty('result');
  });
});

describe('orphanResultStep', () => {
  it('keeps a result whose call is not recorded as a step of its own', () => {
    const answer = stored(9, 'tool_result', {
      tool_use_id: 'gone',
      output: 'late',
      is_error: true,
    });
    expect(orphanResultStep(answer, answer.payload!, 'gone')).toEqual({
      key: 'tool-result:job-1:1:9',
      kind: 'tool',
      jobId: 'job-1',
      turnNo: 2,
      attemptId: 1,
      stepNo: 0,
      anchorEventId: 9,
      sourceEvents: [answer],
      lane: 'tools',
      actor: 'tool',
      label: 'Tool result',
      labelKey: 'toolResult',
      detail: 'late',
      at: AT,
      isError: true,
      status: 'recorded',
      truncated: false,
      timing: { source: 'session_timestamps', startedAt: null, finishedAt: AT, durationMs: null },
      callId: 'gone',
      result: { text: 'late', isError: true, exitCode: null, eventIds: [9] },
    });
  });

  it('names no call for a result that names none', () => {
    const answer = stored(
      9,
      'tool_result',
      { content: 'x', truncated: true },
      { created_at: null },
    );
    const step = orphanResultStep(answer, answer.payload!, '');
    expect(step).not.toHaveProperty('callId');
    expect(step).toMatchObject({ truncated: true, at: null, isError: false });
    expect(step.timing.finishedAt).toBeNull();
  });
});

describe('readRecord', () => {
  it('reads a lifecycle record as failed from any of its failure marks', () => {
    for (const payload of [
      { phase: 'result', is_error: true },
      { phase: 'result', error: 'exit 1' },
      { phase: 'result', status: 'failed' },
      { phase: 'result', status: 'error' },
      { phase: 'failed' },
    ]) {
      const reading = readRecord(stored(1, 'lifecycle', payload), payload);
      expect(reading).toMatchObject({ lifecycleFailure: true, diagnostic: false });
    }
    const started = { phase: 'started', error: '' };
    expect(readRecord(stored(1, 'lifecycle', started), started)).toMatchObject({
      lifecycleFailure: false,
      diagnostic: true,
    });
    const error = { error: 'boom' };
    expect(readRecord(stored(1, 'error', error), error)).toMatchObject({
      lifecycleFailure: false,
      diagnostic: false,
    });
  });

  it('reads runtime bookkeeping, usage and orphan output as diagnostics', () => {
    const progress = codex(1, 'turn/started', {});
    expect(readRecord(progress, progress.payload!)).toMatchObject({
      runtimeNotification: true,
      diagnostic: true,
      notification: { method: 'turn/started', params: {} },
    });
    const output = stored(2, 'tool_output', { tool_use_id: 'x', text: 'out' });
    expect(readRecord(output, output.payload!)).toMatchObject({
      runtimeNotification: true,
      notification: null,
    });
    const usage = stored(3, 'usage', { output_tokens: 3 });
    expect(readRecord(usage, usage.payload!)).toMatchObject({
      runtimeNotification: false,
      diagnostic: true,
    });
  });

  it('keeps a protocol error, an unknown notification and a plain raw line visible', () => {
    for (const event of [
      codex(1, 'error', { message: 'disconnected' }),
      codex(2, 'model/rerouted', { summary: 'switched' }),
      stored(3, 'raw', { text: 'a line' }),
    ]) {
      expect(readRecord(event, event.payload!)).toMatchObject({
        runtimeNotification: false,
        diagnostic: false,
      });
    }
    const raw = stored(3, 'raw', { text: 'a line' });
    expect(readRecord(raw, raw.payload!).notification).toBeNull();
  });

  it('reads the row and the harness the record reports', () => {
    const payload = { phase: 'init', harness: { tools: ['Bash'] } };
    const reading = readRecord(stored(1, 'lifecycle', payload), payload);
    expect(reading.row).toMatchObject({ label: 'init', lane: 'other', actor: 'runtime' });
    expect(reading.harness?.tools).toEqual(['Bash']);
    expect(readRecord(stored(1, 'lifecycle', {}), {}).harness).toBeNull();
  });
});

describe('eventStep', () => {
  const step = (event: AgentThreadEventApi, key = 'event:job-1:1:1') =>
    eventStep(event, event.payload!, key, readRecord(event, event.payload!));

  it('starts a runtime log with one record, as a diagnostic', () => {
    const progress = codex(1, 'thread/started', { thread: { id: 'th' } });
    expect(step(progress, 'runtime:job-1:1')).toEqual({
      key: 'runtime:job-1:1',
      kind: 'event',
      jobId: 'job-1',
      turnNo: 2,
      attemptId: 1,
      stepNo: 0,
      anchorEventId: 1,
      sourceEvents: [progress],
      lane: 'other',
      actor: 'runtime',
      label: 'Runtime records',
      labelKey: 'runtimeRecords',
      detail: '1 runtime record',
      at: AT,
      isError: false,
      status: 'recorded',
      truncated: false,
      timing: NO_TIMING,
      diagnostic: true,
    });
  });

  it('names a notification by its method and shows its own summary', () => {
    expect(step(codex(1, 'model/rerouted', { summary: 's', message: 'm' }))).toMatchObject({
      label: 'model/rerouted',
      detail: 's',
      status: 'recorded',
      isError: false,
    });
    expect(step(codex(1, 'configWarning', { message: 'm', error: 'e' })).detail).toBe('m');
    expect(step(codex(1, 'account/updated', { plan: 'pro' })).detail).toBe('{"plan":"pro"}');
    expect(step(codex(1, 'warning', { error: 'quota low' }))).toMatchObject({
      label: 'warning',
      detail: 'quota low',
      status: 'failed',
      isError: true,
    });
  });

  it('shows any other record as its row, failed when it is an error or a failed lifecycle', () => {
    const unknown = stored(1, 'future_record', { text: 'new' }, { created_at: null });
    const shown = step(unknown);
    expect(shown).toMatchObject({ label: 'future_record', detail: 'new', status: 'recorded' });
    expect(shown.at).toBeNull();
    expect(shown).not.toHaveProperty('diagnostic');
    expect(step(stored(1, 'error', { message: 'boom' }))).toMatchObject({
      status: 'failed',
      isError: true,
    });
    expect(step(stored(1, 'lifecycle', { phase: 'failed' }))).toMatchObject({
      label: 'failed',
      status: 'failed',
      isError: true,
    });
  });

  it('carries the harness a lifecycle record reports, and its truncation', () => {
    const init = stored(1, 'lifecycle', {
      phase: 'init',
      truncated: true,
      harness: { permission_mode: 'plan' },
    });
    const shown = step(init);
    expect(shown).toMatchObject({ truncated: true, diagnostic: true });
    expect(shown.harness?.permissionMode).toBe('plan');
    expect(Object.keys(shown).slice(-2)).toEqual(['harness', 'diagnostic']);
  });
});
