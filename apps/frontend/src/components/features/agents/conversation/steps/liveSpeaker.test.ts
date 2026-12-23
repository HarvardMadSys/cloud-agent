import { describe, expect, it } from 'vitest';

import type { LiveTool } from '../../trajectory/agentLiveStatus';
import type { AgentEvent, ToolUseEvent } from '../../types';
import { backgroundCaller, callingGroup, isLiveCall, liveSpeaker } from './liveSpeaker';
import type {
  ChatBlock,
  ChatRow,
  EventChatRow,
  SetupChatRow,
  StepChatRow,
  SubagentChatRow,
} from './types';

function call(id: string | undefined, change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return { kind: 'tool_use', tool: 'Bash', detail: 'ls', id, resultState: 'waiting', ...change };
}

function step(event: ToolUseEvent): StepChatRow {
  const blockKey = `job:${event.id}`;
  return { kind: 'step', key: blockKey, anchors: [blockKey], calls: [{ event, blockKey }] };
}

function subagent(event: ToolUseEvent, steps: StepChatRow[]): SubagentChatRow {
  const { calls, ...row } = step(event);
  return { ...row, kind: 'subagent', call: calls[0], steps };
}

function note(event: AgentEvent, index = 0): EventChatRow {
  const key = `job:note:${index}`;
  return { kind: 'event', key, anchors: [key], event, index };
}

const setup = (state: SetupChatRow['state']): SetupChatRow => ({
  kind: 'setup',
  key: 'job:setup',
  anchors: ['job:setup'],
  phases: [],
  state,
});

const block = (row: ChatRow): ChatBlock => ({ kind: 'row', row });
const group = (...rows: ChatRow[]): ChatBlock => ({ kind: 'group', key: 'job:group', rows });
const stretch = (...rows: ChatRow[]): ChatBlock => ({
  kind: 'stretch',
  key: 'job:stretch',
  rows,
  steps: rows.length,
  failed: 0,
});
const tool = (event: ToolUseEvent): LiveTool => ({ call: event });

const MESSAGE = block(note({ kind: 'message', text: 'Now running the tests:' }));
const RETRY = note({ kind: 'model_retry', attempt: 2 }, 1);

describe('what says what the running agent does', () => {
  it("is the group with the running call's own row, wherever it stands", () => {
    const running = group(step(call('z', { resultState: 'received' })), step(call('a')));
    expect(liveSpeaker([running, MESSAGE], tool(call('a')))).toBe(running);
    // Also in Compact, before the line of the steps after it.
    expect(liveSpeaker([running, stretch(step(call('b')))], tool(call('a')))).toBe(running);
  });

  it('is no group that folds the row of the running call away', () => {
    const [first, folded] = [step(call('a', { resultState: 'received' })), step(call('b'))];
    const blocks = [MESSAGE, group(first, folded)];
    expect(callingGroup(blocks, tool(call('b')))).toBe(blocks[1]);
    expect(liveSpeaker(blocks, tool(call('b')), [folded])).toBeUndefined();
    expect(callingGroup(blocks, tool(call('a')))).toBeUndefined();
    expect(callingGroup(blocks, undefined)).toBeUndefined();
  });

  it('is the group of the subagent the running call belongs to', () => {
    const running = group(subagent(call('agent'), [step(call('nested'))]));
    expect(liveSpeaker([running, MESSAGE], tool(call('nested')))).toBe(running);
    expect(liveSpeaker([running, MESSAGE], tool(call('agent')))).toBe(running);
  });

  it('is no row while the running call draws none, or its row says it ended', () => {
    const other = group(step(call('a', { resultState: 'received' })));
    expect(liveSpeaker([other], tool(call('todo')))).toBeUndefined();
    expect(liveSpeaker([other], tool(call('a')))).toBeUndefined();
  });

  it("is Compact's line only while nothing has come after it", () => {
    const line = stretch(step(call('a')));
    expect(liveSpeaker([MESSAGE, line], tool(call('a')))).toBe(line);
    expect(liveSpeaker([MESSAGE, line], undefined)).toBe(line);
    expect(liveSpeaker([line, MESSAGE], tool(call('a')))).toBeUndefined();
  });

  it('is a setup under way or a request being retried, at the end', () => {
    const settingUp = block(setup('running'));
    expect(liveSpeaker([settingUp], undefined)).toBe(settingUp);
    expect(liveSpeaker([block(setup('ready'))], undefined)).toBeUndefined();
    const retrying = block({ ...RETRY, newest: true });
    expect(liveSpeaker([MESSAGE, retrying], undefined)).toBe(retrying);
    expect(liveSpeaker([retrying, MESSAGE], undefined)).toBeUndefined();
    // Something it does not draw, such as a to-do call, came after the retry.
    expect(liveSpeaker([MESSAGE, block(RETRY)], undefined)).toBeUndefined();
  });

  it('is nothing before anything is recorded', () => {
    expect(liveSpeaker([], undefined)).toBeUndefined();
  });
});

describe('the running call', () => {
  it('is found by its record where the runtime gave it no id', () => {
    const unnamed = call(undefined, { sourceEventId: 7 });
    expect(isLiveCall(unnamed, tool(unnamed))).toBe(true);
    expect(isLiveCall(call(undefined, { sourceEventId: 8 }), tool(unnamed))).toBe(false);
    expect(isLiveCall(call(undefined), tool(call(undefined)))).toBe(false);
  });
});

describe('a subagent that runs on after its start', () => {
  const nested = step(call('b', { parentToolUseId: 'a' }));

  it('is found by its own running call, and passed over while it is silent', () => {
    const sent = subagent(call('a', { resultState: 'received' }), [nested]);
    const blocks = [group(sent), MESSAGE];
    expect(backgroundCaller(blocks, tool(call('b')))).toBe(sent);
    expect(liveSpeaker(blocks, tool(call('b')))).toBe(blocks[0]);
    expect(liveSpeaker(blocks, tool(call('b')), [sent])).toBeUndefined();
    expect(backgroundCaller(blocks, tool(call('c')))).toBeUndefined();
  });

  it('is none that its start still waits for', () => {
    expect(
      backgroundCaller([group(subagent(call('a'), [nested]))], tool(call('b'))),
    ).toBeUndefined();
  });
});
