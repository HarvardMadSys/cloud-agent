import { describe, expect, it } from 'vitest';

import type { AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import {
  assistantKeyOf,
  callIdOf,
  jobIdOf,
  messageIdOf,
  resultCallIdOf,
  scopeOf,
  toolStepKey,
  turnNoOf,
  usageIdOf,
} from './trajectoryStepIdentity';

function jobEvent(over: Partial<AgentJobEventApi> = {}): AgentJobEventApi {
  return {
    id: 7,
    attempt_id: 2,
    seq: 7,
    event_type: 'message',
    payload: {},
    created_at: null,
    ...over,
  };
}

function threadEvent(over: Partial<AgentThreadEventApi> = {}): AgentThreadEventApi {
  return { ...jobEvent(), job_id: 'job-1', turn_no: 3, ...over };
}

describe('the job, turn and scope of a record', () => {
  it('reads the job and turn a conversation read labels its records with', () => {
    expect(jobIdOf(threadEvent())).toBe('job-1');
    expect(turnNoOf(threadEvent())).toBe(3);
    expect(scopeOf(threadEvent())).toBe('job-1:2');
  });

  it("reads a job's own record as no job and the first turn", () => {
    expect(jobIdOf(jobEvent())).toBe('');
    expect(turnNoOf(jobEvent())).toBe(1);
    expect(scopeOf(jobEvent())).toBe(':2');
  });
});

describe('the ids a payload records', () => {
  it('reads a usage id only when it is text', () => {
    expect(usageIdOf({ usage_id: 'msg_1' })).toBe('msg_1');
    expect(usageIdOf({ usage_id: 7 })).toBe('');
    expect(usageIdOf({})).toBe('');
  });

  it('names a message by its native item, then by its usage id', () => {
    expect(messageIdOf({ native_item_id: 'item_1', usage_id: 'msg_1' })).toBe('item_1');
    expect(messageIdOf({ native_item_id: 7, usage_id: 'msg_1' })).toBe('msg_1');
    expect(messageIdOf({})).toBe('');
  });

  it('reads the id of a call only from a call record', () => {
    expect(callIdOf(jobEvent({ event_type: 'tool_use', payload: { id: 't1' } }))).toBe('t1');
    expect(callIdOf(jobEvent({ event_type: 'tool_use', payload: { id: 7 } }))).toBe('7');
    expect(callIdOf(jobEvent({ event_type: 'tool_use', payload: null }))).toBe('');
    expect(callIdOf(jobEvent({ event_type: 'tool_result', payload: { id: 't1' } }))).toBe('');
  });

  it('reads the call a result answers only from a result record', () => {
    const result = { tool_use_id: 't1' };
    expect(resultCallIdOf(jobEvent({ event_type: 'tool_result', payload: result }))).toBe('t1');
    expect(resultCallIdOf(jobEvent({ event_type: 'tool_result', payload: {} }))).toBe('');
    expect(resultCallIdOf(jobEvent({ event_type: 'tool_output', payload: result }))).toBe('');
  });
});

describe('step keys', () => {
  it("keys an assistant step by its message id, or by the record's own id without one", () => {
    expect(assistantKeyOf(threadEvent(), 'msg_1')).toBe('assistant:job-1:2:msg_1');
    expect(assistantKeyOf(threadEvent(), '')).toBe('assistant:job-1:2:event:7');
    expect(assistantKeyOf(jobEvent(), 'msg_1')).toBe('assistant::2:msg_1');
  });

  it("keys a tool step by the call's id, read from the record unless given", () => {
    const call = threadEvent({ event_type: 'tool_use', payload: { id: 't1' } });
    expect(toolStepKey(call)).toBe('tool:job-1:2:t1');
    expect(toolStepKey(call, 'projected')).toBe('tool:job-1:2:projected');
    expect(toolStepKey(jobEvent({ event_type: 'tool_use', payload: { id: 't1' } }))).toBe(
      'tool::2:t1',
    );
  });

  it('keys a call with no recorded id by its own record', () => {
    expect(toolStepKey(threadEvent({ event_type: 'tool_use', payload: {} }))).toBe(
      'tool:job-1:2:event:7',
    );
    // A record that is not a call has no call id of its own either.
    expect(toolStepKey(threadEvent())).toBe('tool:job-1:2:event:7');
    expect(toolStepKey(threadEvent(), '')).toBe('tool:job-1:2:event:7');
  });
});
