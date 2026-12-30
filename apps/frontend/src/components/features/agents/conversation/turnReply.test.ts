import { describe, expect, it } from 'vitest';
import type { AgentEvent, AgentJobState, AgentThreadMessage } from '../types';
import { endedWithoutReply } from './turnReply';

function turn({
  state = 'needs_review',
  events = [],
  messages = [],
  fallbackResponses = [],
}: {
  state?: AgentJobState;
  events?: AgentEvent[];
  messages?: AgentThreadMessage[];
  fallbackResponses?: AgentThreadMessage[];
}) {
  return { state, events, messages, fallbackResponses };
}

function message(role: 'user' | 'assistant', content: string): AgentThreadMessage {
  return { id: role === 'user' ? 1 : 2, role, content, jobId: 'turn' };
}

const STARTED: AgentEvent = { kind: 'lifecycle', text: 'started' };
const PROMPT = message('user', 'Just run `echo hi` and tell me the output');

describe('endedWithoutReply', () => {
  it('is a completed turn that shows only that it ran (#1693)', () => {
    expect(endedWithoutReply(turn({ events: [STARTED], messages: [PROMPT] }))).toBe(true);
    // Reasoning is not addressed to the reader: the turn still owes an answer.
    expect(
      endedWithoutReply(turn({ events: [STARTED, { kind: 'thinking', text: 'Let me run it.' }] })),
    ).toBe(true);
    // Nor is a message the owner sent into it, from the log or from its stored copy.
    expect(
      endedWithoutReply(turn({ events: [STARTED, { kind: 'user_message', text: 'hurry' }] })),
    ).toBe(true);
    const steered = { ...message('user', 'hurry'), id: 3, midTurn: true };
    expect(endedWithoutReply(turn({ events: [STARTED], messages: [PROMPT, steered] }))).toBe(true);
  });

  it('is not a turn that answered, in its log or in its durable copy', () => {
    expect(endedWithoutReply(turn({ events: [STARTED, { kind: 'message', text: 'hi' }] }))).toBe(
      false,
    );
    expect(endedWithoutReply(turn({ messages: [PROMPT, message('assistant', 'hi')] }))).toBe(false);
    expect(endedWithoutReply(turn({ fallbackResponses: [message('assistant', 'hi')] }))).toBe(
      false,
    );
    // A blank reply is no answer, in the log or in the durable copy.
    expect(endedWithoutReply(turn({ messages: [PROMPT, message('assistant', '  ')] }))).toBe(true);
    expect(endedWithoutReply(turn({ events: [STARTED, { kind: 'message', text: ' \n' }] }))).toBe(
      true,
    );
  });

  it('is not a turn whose tools did its work, without closing text', () => {
    const call: AgentEvent = {
      kind: 'tool_use',
      tool: 'Bash',
      detail: 'echo hi',
      resultState: 'received',
    };
    expect(endedWithoutReply(turn({ events: [STARTED, call] }))).toBe(false);
    expect(
      endedWithoutReply(
        turn({ events: [{ kind: 'tool_result', text: 'hi', resultState: 'received' }] }),
      ),
    ).toBe(false);
  });

  it('is not a turn whose answer is the pull request it opened', () => {
    // `done` is a success with the turn's own `published_pr_url`.
    expect(endedWithoutReply(turn({ state: 'done', events: [STARTED] }))).toBe(false);
  });

  it('is not a turn whose log says that the owner stopped it', () => {
    const stopped: AgentEvent = { kind: 'lifecycle', text: 'cancelled_by_owner' };
    expect(endedWithoutReply(turn({ events: [stopped] }))).toBe(false);
  });

  it('is never a turn that is still going, failed or was stopped: those have their own card', () => {
    for (const state of ['queued', 'running', 'failed', 'cancelled'] as const) {
      expect(endedWithoutReply(turn({ state, events: [STARTED] }))).toBe(false);
    }
  });
});
