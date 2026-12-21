import { describe, expect, it } from 'vitest';
import type { AgentEvent, AgentJobState, AgentThreadMessage } from '../types';
import { endedWithoutReply } from './turnReply';

function turn({
  state = 'done',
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
  return { id: role === 'user' ? 1 : 2, role, content, jobId: 'turn', createdAt: null };
}

const FINISHED: AgentEvent = { kind: 'lifecycle', text: 'result' };
const PROMPT = message('user', 'Just run `echo hi` and tell me the output');

describe('endedWithoutReply', () => {
  it('is a completed turn that shows only that the agent finished (#1693)', () => {
    expect(endedWithoutReply(turn({ events: [FINISHED], messages: [PROMPT] }))).toBe(true);
    expect(endedWithoutReply(turn({ state: 'needs_review', events: [FINISHED] }))).toBe(true);
    // Reasoning is not addressed to the reader: the turn still owes an answer.
    expect(
      endedWithoutReply(turn({ events: [{ kind: 'thinking', text: 'Let me run it.' }, FINISHED] })),
    ).toBe(true);
    // Nor is a message the owner sent into it.
    expect(
      endedWithoutReply(turn({ events: [{ kind: 'user_message', text: 'hurry' }, FINISHED] })),
    ).toBe(true);
  });

  it('is not a turn that answered, in its log or in its durable copy', () => {
    expect(endedWithoutReply(turn({ events: [{ kind: 'message', text: 'hi' }, FINISHED] }))).toBe(
      false,
    );
    expect(endedWithoutReply(turn({ messages: [PROMPT, message('assistant', 'hi')] }))).toBe(false);
    expect(endedWithoutReply(turn({ fallbackResponses: [message('assistant', 'hi')] }))).toBe(
      false,
    );
    // A blank durable reply is no answer.
    expect(endedWithoutReply(turn({ messages: [PROMPT, message('assistant', '  ')] }))).toBe(true);
  });

  it('is not a turn whose tools did its work, without closing text', () => {
    const call: AgentEvent = { kind: 'tool_use', tool: 'Bash', detail: 'echo hi', id: 'call-1' };
    expect(endedWithoutReply(turn({ events: [call, FINISHED] }))).toBe(false);
    expect(
      endedWithoutReply(turn({ events: [{ kind: 'tool_result', text: 'hi', isError: false }] })),
    ).toBe(false);
    expect(endedWithoutReply(turn({ events: [{ kind: 'terminal', text: 'hi' }] }))).toBe(false);
  });

  it('is not a turn whose answer is a pull request the platform opened, or that the owner stopped', () => {
    for (const phase of ['published', 'shared_snapshot_published', 'cancelled_by_owner']) {
      expect(endedWithoutReply(turn({ events: [{ kind: 'lifecycle', text: phase }] }))).toBe(false);
    }
  });

  it('is never a turn that is still going, failed or was stopped: those have their own card', () => {
    for (const state of ['queued', 'running', 'failed', 'cancelled'] as const) {
      expect(endedWithoutReply(turn({ state, events: [FINISHED] }))).toBe(false);
    }
  });
});
