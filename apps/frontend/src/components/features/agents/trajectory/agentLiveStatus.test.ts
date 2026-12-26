import { describe, expect, it } from 'vitest';
import type { AgentJobEventApi } from '@/lib/api/agents';
import { toDisplayJob } from '../adapt/jobAdapter';
import { createTurnLogProjector } from '../adapt/turnLog';
import { liveStatusReader } from './agentLiveStatus';
import { jobRow } from '@/test/agentJobs';

const job = jobRow({ id: 'job', state: 'running', current_attempt_id: 2 });
const agentLiveStatus = (...args: Parameters<ReturnType<typeof createTurnLogProjector>>) =>
  createTurnLogProjector()(...args).liveStatus;
const liveNote = (...args: Parameters<typeof agentLiveStatus>) => agentLiveStatus(...args)?.note;
function event(
  id: number,
  event_type: string,
  payload: Record<string, unknown> = {},
  attempt_id = 2,
): AgentJobEventApi {
  return { id, seq: id, attempt_id, event_type, payload, created_at: null };
}

function timedEvent(
  id: number,
  event_type: string,
  created_at: string | null,
  payload: Record<string, unknown> = {},
  attempt_id = 2,
): AgentJobEventApi {
  return { ...event(id, event_type, payload, attempt_id), created_at };
}

const start = '2026-10-10T12:00:00Z';
const later = '2026-10-10T12:00:05Z';
const end = '2026-10-10T12:00:10Z';

describe('live agent status', () => {
  it('says nothing while the turn waits for a sign-in, and times the agent’s start from it', () => {
    const events = [timedEvent(1, 'lifecycle', start, { phase: 'workspace_ready' })];
    expect(liveNote(job, events)).toBe('Starting agent');
    events.push(timedEvent(2, 'lifecycle', start, { phase: 'subscription_sign_in_waiting' }));
    expect(agentLiveStatus(job, events)).toBeUndefined();
    events.push(timedEvent(3, 'lifecycle', later, { phase: 'subscription_signed_in' }));
    expect(agentLiveStatus(job, events)).toEqual({ note: 'Starting agent', startedAt: later });
  });

  it('keeps workspace setup quiet, then waits once the prompt is dispatched', () => {
    const events = [
      event(1, 'lifecycle', { phase: 'started' }),
      event(2, 'lifecycle', { phase: 'workspace_preparing' }),
      event(3, 'lifecycle', { phase: 'checked_out' }),
    ];
    expect(liveNote(job, events)).toBeUndefined();
    events.push(event(4, 'lifecycle', { phase: 'turn_started' }));
    expect(liveNote(job, events)).toBe('Waiting for first response');
  });

  describe('between the sandbox getting ready and the agent’s first output', () => {
    /** The note and its start after each record of a turn that `runtime` runs. */
    const phases = (runtime: string, records: AgentJobEventApi[]) => {
      const reader = liveStatusReader({ ...job, runtime })!;
      return records.map((record) => {
        reader.read(record);
        return reader.status();
      });
    };
    const setUp = (resident_state: string) => [
      timedEvent(1, 'lifecycle', start, { phase: 'started', resident_state }),
      timedEvent(2, 'lifecycle', start, { phase: 'workspace_ready' }),
    ];
    const starting = { note: 'Starting agent', startedAt: start };
    const firstResponse = (startedAt: string) => ({
      note: 'Waiting for first response',
      startedAt,
    });

    it('starts Claude Code until its init, which follows the prompt’s handover', () => {
      expect(
        phases('claude-code', [
          ...setUp('stopped'),
          timedEvent(3, 'lifecycle', later, { phase: 'turn_started' }),
          timedEvent(4, 'lifecycle', end, { phase: 'init' }),
          timedEvent(5, 'lifecycle', end, { phase: 'api_retry' }),
          timedEvent(6, 'thinking', end, { text: 'Plan' }),
        ]),
      ).toEqual([
        undefined,
        starting,
        starting,
        firstResponse(end),
        firstResponse(end),
        { note: 'Waiting for LLM response', startedAt: end },
      ]);
    });

    it.each(['codex', 'opencode'])(
      'starts %s until the handover, which its handshake precedes',
      (runtime) => {
        expect(
          phases(runtime, [
            ...setUp('stopped'),
            timedEvent(3, 'lifecycle', later, { phase: 'turn_started' }),
            timedEvent(4, 'message', end, { text: 'Hello' }),
          ]),
        ).toEqual([
          undefined,
          starting,
          firstResponse(later),
          { note: 'Waiting for LLM response', startedAt: end },
        ]);
      },
    );

    it('does not say a process that still runs from an earlier turn is starting', () => {
      expect(
        phases('claude-code', [
          ...setUp('live'),
          timedEvent(3, 'lifecycle', later, { phase: 'turn_started' }),
          timedEvent(4, 'lifecycle', end, { phase: 'init' }),
        ]),
      ).toEqual([undefined, firstResponse(start), firstResponse(start), firstResponse(start)]);
    });

    it('leaves the start at the agent’s first output, whatever the CLI recorded before it', () => {
      expect(
        phases('claude-code', [
          ...setUp('stopped'),
          timedEvent(3, 'tool_use', later, { id: 'a' }),
          timedEvent(4, 'tool_result', end, { tool_use_id: 'a' }),
        ]).map((status) => status?.note),
      ).toEqual([undefined, 'Starting agent', 'Running tool call', 'Waiting for LLM response']);
    });
  });

  it('switches between tool activity and model waiting, even after a tool error', () => {
    const events = [event(1, 'lifecycle', { phase: 'init' })];
    expect(liveNote(job, events)).toBe('Waiting for first response');
    events.push(event(2, 'tool_use', { id: 'a', name: 'Bash' }));
    expect(liveNote(job, events)).toBe('Running tool call');
    events.push(event(3, 'tool_result', { tool_use_id: 'a', content: '', is_error: true }));
    expect(liveNote(job, events)).toBe('Waiting for LLM response');
    events.push(event(4, 'tool_use', { id: 'b', name: 'Read' }));
    expect(liveNote(job, events)).toBe('Running tool call');
  });

  it('keeps parallel calls active until every matching result arrives', () => {
    const events = [
      event(1, 'tool_use', { id: 'a' }),
      event(2, 'tool_use', { id: 'b' }),
      event(3, 'tool_result', { tool_use_id: 'a', content: 'done' }),
      event(4, 'usage', { output_tokens: 10 }),
    ];
    expect(liveNote(job, events)).toBe('Running tool call');
    events.push(event(5, 'tool_result', { tool_use_id: 'b', content: 'failed', is_error: true }));
    expect(liveNote(job, events)).toBe('Waiting for LLM response');
  });

  it('does not settle a call from an unrelated result ID', () => {
    const events = [
      event(1, 'tool_use', { id: 'a' }),
      event(2, 'tool_result', { tool_use_id: 'other' }),
    ];
    expect(liveNote(job, events)).toBe('Running tool call');
  });

  it('keeps a committed native plan update from appearing as a pending tool', () => {
    const plan = event(2, 'raw', {
      protocol: 'codex-app-server',
      notification: {
        method: 'turn/plan/updated',
        params: { turnId: 'turn', plan: [{ step: 'Inspect the parser', status: 'inProgress' }] },
      },
    });
    expect(liveNote(job, [plan])).toBe('Waiting for LLM response');
    expect(liveNote(job, [event(1, 'tool_use', { id: 'shell', name: 'Bash' }), plan])).toBe(
      'Running tool call',
    );
  });

  it.each(['completed', 'failed', 'interrupted'])(
    'recognizes a completion-only native subagent call with status %s',
    (status) => {
      expect(
        liveNote(job, [
          event(1, 'raw', {
            protocol: 'codex-app-server',
            notification: {
              method: 'item/completed',
              params: {
                item: {
                  id: 'delegate',
                  type: 'collabAgentToolCall',
                  tool: 'spawnAgent',
                  status,
                  receiverThreadIds: ['reviewer'],
                  agentsStates: { reviewer: { status: 'running' } },
                },
              },
            },
          }),
        ]),
      ).toBe('Waiting for LLM response');
    },
  );

  it('shows response streaming from reply previews and returns to waiting at a message boundary', () => {
    const events = [
      event(1, 'raw', { protocol: 'reply-preview', preview_id: 'reply', delta: 'Hello' }),
    ];
    expect(liveNote(job, events)).toBe('Receiving LLM response');
    events.push(
      event(2, 'raw', {
        protocol: 'reply-preview',
        preview_id: 'reply',
        delta: 'Revised reply',
        reset: true,
      }),
    );
    expect(liveNote(job, events)).toBe('Receiving LLM response');
    events.push(event(3, 'message', { preview_id: 'reply', text: 'Revised reply' }));
    expect(liveNote(job, events)).toBe('Waiting for LLM response');
  });

  it.each(['compact_boundary', 'compaction_aborted'])(
    'says that the conversation is being summarized until %s',
    (phase) => {
      const events = [event(1, 'lifecycle', { phase: 'compaction_start' })];
      expect(liveNote(job, events)).toBe('Summarizing the conversation');
      events.push(event(2, 'raw', { text: 'the next piece' }));
      expect(liveNote(job, events)).toBe('Summarizing the conversation');
      events.push(event(3, 'lifecycle', { phase }));
      expect(liveNote(job, events)).toBe('Waiting for first response');
    },
  );

  it('returns to model waiting on a retry after partial output while retaining pending tools', () => {
    const events = [
      event(1, 'raw', { protocol: 'reply-preview', preview_id: 'reply', delta: 'Partial reply' }),
    ];
    expect(liveNote(job, events)).toBe('Receiving LLM response');
    events.push(event(2, 'lifecycle', { phase: 'api_retry', retry_delay_ms: 5000 }));
    expect(liveNote(job, events)).toBe('Waiting for LLM response');
    expect(liveNote(job, [event(0, 'tool_use', { id: 'parallel' }), ...events])).toBe(
      'Running tool call',
    );
    events.push(
      event(3, 'raw', { protocol: 'reply-preview', preview_id: 'reply', delta: 'Resumed' }),
    );
    expect(liveNote(job, events)).toBe('Receiving LLM response');
  });

  it('reads Codex turn and response notifications without showing raw content', () => {
    const notification = (method: string, params = {}) => ({
      protocol: 'codex-app-server',
      notification: { method, params },
    });
    const events = [event(1, 'raw', notification('turn/started'))];
    expect(liveNote(job, events)).toBe('Waiting for first response');
    events.push(
      event(2, 'raw', notification('item/agentMessage/delta', { itemId: 'r', delta: 'Hello' })),
    );
    expect(liveNote(job, events)).toBe('Receiving LLM response');
    events.push(event(3, 'lifecycle', { phase: 'result', status: 'completed' }));
    expect(liveNote(job, events)).toBeUndefined();
  });

  it('ignores a superseded attempt, even when its tool ID is reused', () => {
    const events = [
      event(1, 'tool_use', { id: 'a' }, 1),
      event(2, 'lifecycle', { phase: 'turn_started' }),
      event(3, 'tool_use', { id: 'a' }),
      event(4, 'tool_result', { tool_use_id: 'a' }, 1),
    ];
    expect(liveNote(job, events)).toBe('Running tool call');
    events.push(event(5, 'tool_result', { tool_use_id: 'a' }));
    expect(liveNote(job, events)).toBe('Waiting for LLM response');
    expect(liveNote({ ...job, current_attempt_id: 3 }, events)).toBeUndefined();
  });

  it('ignores another turn when given a thread event stream', () => {
    expect(
      liveNote(job, [
        { ...event(1, 'tool_use', { id: 'a' }), job_id: 'other' } as AgentJobEventApi,
        event(2, 'lifecycle', { phase: 'turn_started' }),
      ]),
    ).toBe('Waiting for first response');
  });

  it.each(['queued', 'cancelled'] as const)('clears status for a %s job', (state) => {
    expect(liveNote({ ...job, state }, [event(1, 'tool_use', { id: 'a' })])).toBeUndefined();
  });

  it('clears activity when there is no active attempt', () => {
    expect(
      liveNote({ ...job, current_attempt_id: null }, [event(1, 'tool_use', { id: 'a' })]),
    ).toBeUndefined();
  });

  it.each(['result', 'shared_workspace_settled'])(
    'clears pending activity at %s before the job row catches up',
    (phase) => {
      expect(
        liveNote(job, [
          event(1, 'tool_use', { id: 'a' }),
          event(2, 'lifecycle', { phase }),
          event(3, 'tool_result', { tool_use_id: 'a' }),
          event(4, 'raw', { protocol: 'reply-preview', preview_id: 'late', delta: 'Late output' }),
        ]),
      ).toBeUndefined();
    },
  );

  it.each(['attempt_superseded', 'error'])('clears activity on %s', (event_type) => {
    expect(
      liveNote(job, [event(1, 'tool_use', { id: 'a' }), event(2, event_type)]),
    ).toBeUndefined();
  });

  it('says how far the attempt has got: set up, at work, then its turn over for good', () => {
    const stages = (events: AgentJobEventApi[]) => {
      const reader = liveStatusReader(job)!;
      return events.map((record) => {
        reader.read(record);
        return reader.stage();
      });
    };
    expect(
      stages([
        event(1, 'lifecycle', { phase: 'started' }),
        event(2, 'lifecycle', { phase: 'checked_out' }),
        event(3, 'lifecycle', { phase: 'workspace_ready' }),
        event(4, 'tool_use', { id: 'a' }),
        event(5, 'lifecycle', { phase: 'result' }),
        // Records the runtime drains after its end do not start the work again.
        event(6, 'tool_result', { tool_use_id: 'a' }),
        event(7, 'lifecycle', { phase: 'turn_started' }),
      ]),
    ).toEqual(['setup', 'setup', 'agent', 'agent', 'settled', 'settled', 'settled']);
    expect(stages([event(1, 'message', { text: 'Looking.' })])).toEqual(['agent']);
    expect(
      stages([
        event(1, 'raw', {
          protocol: 'codex-app-server',
          notification: { method: 'turn/started', params: {} },
        }),
      ]),
    ).toEqual(['agent']);
    expect(stages([event(1, 'lifecycle', { phase: 'shared_workspace_settled' })])).toEqual([
      'settled',
    ]);
  });

  it('stays at work past a result that did not end the turn', () => {
    const reader = liveStatusReader(job)!;
    const read = (record: AgentJobEventApi) => {
      reader.read(record);
      return [reader.stage(), reader.status()?.note];
    };
    read(event(1, 'message', { text: 'started' }));
    // Claude Code answered while a subagent of its own still runs in the background.
    expect(read(event(2, 'lifecycle', { phase: 'result', settles_turn: false }))).toEqual([
      'agent',
      'Waiting for LLM response',
    ]);
    const subagentCall = { id: 'a', parent_tool_use_id: 'toolu_agent' };
    expect(read(event(3, 'tool_use', subagentCall))).toEqual(['agent', 'Running tool call']);
    // A Codex subagent's own turn ended.
    expect(
      read(event(4, 'lifecycle', { phase: 'result', agent_thread_id: 'thread_child' })),
    ).toEqual(['agent', 'Running tool call']);
    expect(read(event(5, 'lifecycle', { phase: 'result' }))).toEqual(['settled', undefined]);
  });

  it('wires the live stage through the API adapter, and leaves it out once the turn ends', () => {
    const api = { ...job, task_prompt: 'Fix tests', repo: 'owner/repo', runtime: 'pi' };
    const events = [event(1, 'lifecycle', { phase: 'started' })];
    expect(toDisplayJob(api, { events }).liveStage).toBe('setup');
    events.push(event(2, 'lifecycle', { phase: 'init' }));
    expect(toDisplayJob(api, { events }).liveStage).toBe('agent');
    events.push(event(3, 'lifecycle', { phase: 'result' }));
    expect(toDisplayJob(api, { events }).liveStage).toBe('settled');
    expect(toDisplayJob({ ...api, state: 'succeeded' }, { events }).liveStage).toBeUndefined();
  });

  it('wires the live note and its start through the API adapter', () => {
    const api = { ...job, task_prompt: 'Fix tests', repo: 'owner/repo', runtime: 'pi' };
    expect(
      toDisplayJob(api, {
        events: [timedEvent(1, 'lifecycle', start, { phase: 'turn_started' })],
      }),
    ).toMatchObject({ liveNote: 'Waiting for first response', liveNoteStartedAt: start });
  });

  it('anchors model waiting to its first visible boundary, including after a reload', () => {
    const events = [
      timedEvent(1, 'lifecycle', start, { phase: 'turn_started' }),
      timedEvent(2, 'lifecycle', later, { phase: 'init' }),
    ];
    expect(agentLiveStatus(job, events)).toEqual({
      note: 'Waiting for first response',
      startedAt: start,
    });

    events.push(
      timedEvent(3, 'thinking', later, { text: 'Working' }),
      timedEvent(4, 'thinking', end, { text: 'Still working' }),
      timedEvent(5, 'usage', end, { output_tokens: 10 }),
    );
    expect(agentLiveStatus(job, events)).toEqual({
      note: 'Waiting for LLM response',
      startedAt: later,
    });
    expect(agentLiveStatus(job, [...events])).toEqual(agentLiveStatus(job, events));
  });

  it('keeps one tool interval across parallel calls and starts waiting when the last returns', () => {
    const events = [
      timedEvent(1, 'lifecycle', start, { phase: 'turn_started' }),
      timedEvent(2, 'tool_use', later, { id: 'a' }),
      timedEvent(3, 'tool_use', end, { id: 'b' }),
      timedEvent(4, 'tool_result', end, { tool_use_id: 'a' }),
      timedEvent(5, 'tool_result', end, { tool_use_id: 'unrelated' }),
      timedEvent(6, 'raw', end, {
        protocol: 'reply-preview',
        preview_id: 'reply',
        delta: 'Progress',
      }),
    ];
    expect(agentLiveStatus(job, events)).toEqual({
      note: 'Running tool call',
      startedAt: later,
      tool: { call: expect.objectContaining({ id: 'b', at: end }) },
    });

    events.push(timedEvent(7, 'tool_result', end, { tool_use_id: 'b', is_error: true }));
    expect(agentLiveStatus(job, events)).toEqual({
      note: 'Waiting for LLM response',
      startedAt: end,
    });
  });

  it('keeps the first response delta as its start and resets at message and retry boundaries', () => {
    const preview = { protocol: 'reply-preview', preview_id: 'reply', delta: 'Hello' };
    const events = [
      timedEvent(1, 'lifecycle', start, { phase: 'turn_started' }),
      timedEvent(2, 'raw', later, preview),
      timedEvent(3, 'raw', end, { ...preview, reset: true }),
    ];
    expect(agentLiveStatus(job, events)).toEqual({
      note: 'Receiving LLM response',
      startedAt: later,
    });

    events.push(timedEvent(4, 'message', end, { preview_id: 'reply', text: 'Hello' }));
    expect(agentLiveStatus(job, events)).toEqual({
      note: 'Waiting for LLM response',
      startedAt: end,
    });
    events.push(timedEvent(5, 'raw', '2026-10-10T12:00:15Z', preview));
    events.push(timedEvent(6, 'lifecycle', '2026-10-10T12:00:20Z', { phase: 'api_retry' }));
    expect(agentLiveStatus(job, events)).toEqual({
      note: 'Waiting for LLM response',
      startedAt: '2026-10-10T12:00:20Z',
    });
  });

  it('uses recorded timestamps through native protocol projections', () => {
    const events = [
      timedEvent(1, 'raw', start, {
        protocol: 'codex-app-server',
        notification: { method: 'turn/started', params: {} },
      }),
      timedEvent(2, 'raw', later, {
        protocol: 'codex-app-server',
        notification: {
          method: 'item/agentMessage/delta',
          params: { itemId: 'reply', delta: 'Hello' },
        },
      }),
      timedEvent(3, 'raw', end, {
        protocol: 'codex-app-server',
        notification: {
          method: 'item/agentMessage/delta',
          params: { itemId: 'reply', delta: ' again' },
        },
      }),
    ];
    expect(agentLiveStatus(job, events)).toEqual({
      note: 'Receiving LLM response',
      startedAt: later,
    });
  });

  it.each([null, 'invalid timestamp'])(
    'does not invent a start when the boundary time is %s',
    (at) => {
      const events = [
        timedEvent(1, 'lifecycle', at, { phase: 'turn_started' }),
        timedEvent(2, 'usage', later),
      ];
      expect(agentLiveStatus(job, events)).toEqual({ note: 'Waiting for first response' });

      events.push(timedEvent(3, 'tool_use', end, { id: 'a' }));
      expect(agentLiveStatus(job, events)).toEqual({
        note: 'Running tool call',
        startedAt: end,
        tool: { call: expect.objectContaining({ id: 'a', at: end }) },
      });
    },
  );

  it('ignores timestamp boundaries belonging to another attempt or conversation turn', () => {
    expect(
      agentLiveStatus(job, [
        timedEvent(1, 'lifecycle', start, { phase: 'turn_started' }, 1),
        {
          ...timedEvent(2, 'tool_use', start, { id: 'a' }),
          job_id: 'other',
        } as AgentJobEventApi,
        timedEvent(3, 'lifecycle', later, { phase: 'turn_started' }),
      ]),
    ).toEqual({ note: 'Waiting for first response', startedAt: later });
  });

  it('names the newest call still running, by its command, and the one before once it returns', () => {
    const events = [
      timedEvent(1, 'tool_use', start, { id: 'a', name: 'Bash', input: { command: 'npm test' } }),
      timedEvent(2, 'tool_use', later, { id: 'b', name: 'Read', input: { file_path: 'a.ts' } }),
    ];
    expect(agentLiveStatus(job, events)?.tool?.call).toMatchObject({
      id: 'b',
      tool: 'Read',
      input: { file_path: 'a.ts' },
      at: later,
    });
    events.push(timedEvent(3, 'tool_result', end, { tool_use_id: 'b' }));
    expect(agentLiveStatus(job, events)).toMatchObject({
      note: 'Running tool call',
      startedAt: start,
      tool: { call: { id: 'a', tool: 'Bash', input: { command: 'npm test' }, at: start } },
    });
    // A call recorded again keeps the start it was first recorded with.
    events.push(timedEvent(4, 'tool_use', end, { id: 'a', name: 'Bash' }));
    expect(agentLiveStatus(job, events)?.tool?.call.at).toBe(start);
    events.push(timedEvent(5, 'tool_result', end, { tool_use_id: 'a' }));
    expect(agentLiveStatus(job, events)?.tool).toBeUndefined();
  });

  it('keeps what a running Codex command printed so far, for that command only', () => {
    const delta = (id: number, itemId: string, text: string) =>
      timedEvent(id, 'raw', later, {
        protocol: 'codex-app-server',
        notification: {
          method: 'item/commandExecution/outputDelta',
          params: { itemId, delta: text },
        },
      });
    const events = [
      timedEvent(1, 'tool_use', start, { id: 'cmd', name: 'commandExecution', input: 'make' }),
      delta(2, 'cmd', 'step 1\n'),
      delta(3, 'other', 'not this call\n'),
      delta(4, 'cmd', 'step 2\n'),
    ];
    expect(agentLiveStatus(job, events)).toMatchObject({
      note: 'Running tool call',
      startedAt: start,
      tool: { call: { id: 'cmd', at: start }, output: 'step 1\nstep 2\n' },
    });
    events.push(delta(5, 'cmd', 'x'.repeat(5000)));
    const output = agentLiveStatus(job, events)?.tool?.output ?? '';
    expect(output).toHaveLength(2000);
    expect(output.endsWith('x')).toBe(true);
    events.push(timedEvent(6, 'tool_result', end, { tool_use_id: 'cmd', exit_code: 0 }));
    expect(agentLiveStatus(job, events)?.tool).toBeUndefined();
  });

  describe('a running OpenCode or Kilo command', () => {
    /** The host's record of a tool part: the CLI sends the whole output again with each piece. */
    const part = (id: number, state: Record<string, unknown>, tool = 'bash', callID = 'cmd') => {
      const properties = { part: { type: 'tool', tool, callID, state } };
      const line = { bridge: 'event', event: { type: 'message.part.updated', properties } };
      return timedEvent(id, 'raw', later, { text: JSON.stringify(line) });
    };
    const running = (output: string) => ({ metadata: { output }, status: 'running', input: {} });
    const call = (name: string) =>
      timedEvent(1, 'tool_use', start, { id: 'cmd', name, input: { command: 'make' } });

    it('keeps the end of what it has printed so far', () => {
      const events = [call('bash'), part(2, running('')), part(3, running('step 1\n'))];
      expect(agentLiveStatus(job, events)).toMatchObject({
        note: 'Running tool call',
        startedAt: start,
        tool: { call: { id: 'cmd', at: start }, output: 'step 1\n' },
      });
      events.push(part(4, running('step 1\nstep 2\n')), part(5, running('other'), 'bash', 'b'));
      expect(agentLiveStatus(job, events)?.tool?.output).toBe('step 1\nstep 2\n');
      events.push(part(6, running(`${'x'.repeat(2500)}end`)));
      expect(agentLiveStatus(job, events)?.tool?.output).toMatch(/^x{1997}end$/);
      events.push(timedEvent(7, 'tool_result', end, { tool_use_id: 'cmd' }));
      expect(agentLiveStatus(job, events)?.tool).toBeUndefined();
    });

    /** `record` as the host stores it: the first 4,000 characters of its line. */
    const stored = (record: AgentJobEventApi) => {
      const text = String(record.payload?.text);
      expect(text.length).toBeGreaterThan(4000);
      return { ...record, payload: { text: text.slice(0, 4000) } };
    };

    it('drops output whose record was cut, since the cut took the newest of it', () => {
      const long = part(3, running(`"callID":"b" ${'y'.repeat(9000)}`));
      const events = [call('bash'), part(2, running('step 1\n')), stored(long)];
      const tool = agentLiveStatus(job, events)?.tool;
      expect(tool).toMatchObject({ call: { id: 'cmd' }, outputCut: true });
      expect(tool?.output).toBeUndefined();
    });

    it('takes no long command for long output', () => {
      const input = { command: 'z'.repeat(9000) };
      const metadata = { output: 'step "1"\n' };
      const tool = (state: Record<string, unknown>) =>
        agentLiveStatus(job, [call('bash'), stored(part(2, state))])?.tool;
      // The whole output came before the cut.
      const kept = tool({ metadata, status: 'running', input });
      expect(kept?.output).toBe('step "1"\n');
      expect(kept?.outputCut).toBeUndefined();
      // The cut came before any of it, so nothing is known.
      const lost = tool({ status: 'running', input, metadata });
      expect(lost).toMatchObject({ call: { id: 'cmd' } });
      expect(lost?.output).toBeUndefined();
      expect(lost?.outputCut).toBeUndefined();
    });

    it('reads no other tool’s metadata as output', () => {
      const events = [call('edit'), part(2, running('a diff'), 'edit')];
      expect(agentLiveStatus(job, events)?.tool?.output).toBeUndefined();
    });
  });

  it('keeps the named call’s identity while nothing about it changes', () => {
    const reader = liveStatusReader(job)!;
    reader.read(timedEvent(1, 'tool_use', start, { id: 'a', name: 'Bash' }));
    const named = reader.status()?.tool;
    reader.read(timedEvent(2, 'usage', later, { output_tokens: 10 }));
    reader.read(timedEvent(3, 'tool_result', later, { tool_use_id: 'unrelated' }));
    expect(reader.status()?.tool).toBe(named);
  });

  it('clears settled timing and ignores late activity before the job state catches up', () => {
    const events = [
      timedEvent(1, 'tool_use', start, { id: 'a' }),
      timedEvent(2, 'lifecycle', later, { phase: 'cancelled_by_owner' }),
      timedEvent(3, 'tool_result', end, { tool_use_id: 'a' }),
      timedEvent(4, 'lifecycle', end, { phase: 'turn_started' }),
    ];
    expect(agentLiveStatus(job, events)).toBeUndefined();
    expect(agentLiveStatus({ ...job, state: 'succeeded' }, events.slice(0, 1))).toBeUndefined();
  });
});
