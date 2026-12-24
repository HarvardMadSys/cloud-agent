import { describe, expect, it } from 'vitest';

import type { AgentJobEventApi } from '@/lib/api/agents';
import type { AgentEvent } from '../types';
import { toDisplayEvent } from './events';
import { ownerFailureMessage } from './jobState';

const AT = '2026-12-20T10:00:00Z';

function stored(
  event_type: string,
  payload: Record<string, unknown> | null = {},
  created_at: string | null = null,
): AgentJobEventApi {
  return { id: 7, attempt_id: 1, seq: 7, event_type, payload, created_at };
}

/** The row equals `expected`, with no other field and its fields in the same order. */
function expectRow(event: AgentJobEventApi, expected: AgentEvent | null) {
  const row = toDisplayEvent(event);
  expect(row).toStrictEqual(expected);
  expect(Object.keys(row ?? {})).toEqual(Object.keys(expected ?? {}));
}

describe('event types', () => {
  it.each([
    'usage',
    'diff',
    'mystery',
    'tool_output',
    'Message',
    '',
    '__proto__',
    'constructor',
    'toString',
    'hasOwnProperty',
  ])('gives no row for %j', (type) => {
    expectRow(stored(type, { text: 'something', phase: 'started' }, AT), null);
  });
});

describe('thinking', () => {
  it('keeps the main agent reasoning', () => {
    expectRow(stored('thinking', { text: 'Plan the change' }, AT), {
      kind: 'thinking',
      text: 'Plan the change',
      sourceEventId: 7,
    });
  });

  it('reads empty text from a missing or empty payload', () => {
    expectRow(stored('thinking', null), { kind: 'thinking', text: '', sourceEventId: 7 });
    expectRow(stored('thinking', { text: 3 }), { kind: 'thinking', text: '', sourceEventId: 7 });
  });

  it("drops a delegated agent's reasoning", () => {
    expectRow(stored('thinking', { text: 'x', parent_tool_use_id: 'task-1' }), null);
    expectRow(stored('thinking', { text: 'x', agent_thread_id: 'thread-2' }), null);
  });
});

describe('message', () => {
  it('keeps the main reply, with its preview id when it has one', () => {
    expectRow(stored('message', { text: 'Done.' }, AT), {
      kind: 'message',
      text: 'Done.',
      sourceEventId: 7,
    });
    expectRow(stored('message', { text: 'Done.', preview_id: 'p1' }), {
      kind: 'message',
      text: 'Done.',
      sourceEventId: 7,
      previewId: 'p1',
    });
    expectRow(stored('message', null), { kind: 'message', text: '', sourceEventId: 7 });
  });

  it("drops a delegated agent's answer", () => {
    expectRow(stored('message', { text: 'x', parent_tool_use_id: 'task-1' }), null);
    expectRow(stored('message', { text: 'x', agent_thread_id: 'thread-2' }), null);
  });
});

describe('user_message', () => {
  it('keeps the text, whoever the payload names as owner', () => {
    expectRow(stored('user_message', { text: 'Also run lint' }, AT), {
      kind: 'user_message',
      text: 'Also run lint',
      sourceEventId: 7,
    });
    expectRow(stored('user_message', { text: 'Hi', parent_tool_use_id: 'task-1' }), {
      kind: 'user_message',
      text: 'Hi',
      sourceEventId: 7,
    });
    expectRow(stored('user_message', null), { kind: 'user_message', text: '', sourceEventId: 7 });
  });
});

describe('tool_use', () => {
  it('fills in a call that recorded nothing', () => {
    const empty = {
      kind: 'tool_use',
      tool: 'Bash',
      id: undefined,
      detail: 'Running tool',
      sourceEventId: 7,
    } as const;
    expectRow(stored('tool_use', {}), empty);
    expectRow(stored('tool_use', null), empty);
  });

  it('carries every recorded field', () => {
    expectRow(
      stored(
        'tool_use',
        {
          name: 'search',
          tool: 'ignored',
          mcp_server: 'docs',
          kind: 'execute',
          id: 'call-1',
          input: { command: ['ls', '-la'] },
          parent_tool_use_id: 'task-1',
          agent_thread_id: 'thread-2',
          native_tool_status: 'completed',
          output: 'a\nb',
          aggregated_output: 'ignored',
          structured_output: { ok: true },
          exit_code: 2,
          truncated: true,
        },
        AT,
      ),
      {
        kind: 'tool_use',
        tool: 'search',
        mcpServer: 'docs',
        nativeKind: 'execute',
        id: 'call-1',
        input: { command: ['ls', '-la'] },
        parentToolUseId: 'task-1',
        resultState: 'received',
        at: AT,
        detail: 'ls -la',
        output: ['a', 'b'],
        structuredOutput: { ok: true },
        outputIsError: true,
        outputTruncated: true,
        sourceEventId: 7,
      },
    );
  });

  it('reads the tool name from `tool`, and the owner from the agent thread', () => {
    expectRow(stored('tool_use', { tool: 'Read', agent_thread_id: 'thread-2', input: null }), {
      kind: 'tool_use',
      tool: 'Read',
      id: undefined,
      input: null,
      parentToolUseId: 'thread-2',
      detail: 'Running tool',
      sourceEventId: 7,
    });
  });

  it("names Codex's shell command Shell, keeping the command as recorded", () => {
    const command = '/bin/bash -lc "cat << \'EOF\' > fizzbuzz.py"';
    expectRow(stored('tool_use', { name: 'commandExecution', id: 'item-1', input: command }), {
      kind: 'tool_use',
      tool: 'Shell',
      id: 'item-1',
      input: command,
      detail: command,
      sourceEventId: 7,
    });
    // Only an own key renames: an inherited property name stays as recorded.
    expect(toDisplayEvent(stored('tool_use', { name: 'constructor' }))).toMatchObject({
      tool: 'constructor',
    });
  });

  it('marks a cancelled call, and no other native status', () => {
    expect(toDisplayEvent(stored('tool_use', { native_tool_status: 'cancelled' }))).toMatchObject({
      resultState: 'cancelled',
    });
    for (const status of ['running', 'unknown']) {
      expect(toDisplayEvent(stored('tool_use', { native_tool_status: status }))).not.toHaveProperty(
        'resultState',
      );
    }
  });

  it.each([
    [{ detail: 'Reading a file', text: 'ignored', input: 'ls' }, 'Reading a file'],
    [{ text: 'Searching', input: 'ls' }, 'Searching'],
    [{ input: 'git status' }, 'git status'],
    [{ input: { command: 'npm test' } }, 'npm test'],
    [{ input: { cmd: 'make check' } }, 'make check'],
    [{ input: { command: ['git', 'diff'] } }, 'git diff'],
    [{ input: { command: ['git', 2] } }, '{\n  "command": [\n    "git",\n    2\n  ]\n}'],
    [{ input: { path: 'a.ts' } }, '{\n  "path": "a.ts"\n}'],
    [{ input: 42 }, '42'],
    [{ input: '' }, 'Running tool'],
  ])('describes %j as %j', (payload, detail) => {
    expect(toDisplayEvent(stored('tool_use', payload))).toMatchObject({ detail });
  });

  it.each([
    [{ output: 'out', aggregated_output: 'agg', stdout: 'std' }, ['out']],
    [{ aggregated_output: 'agg\nmore', stdout: 'std' }, ['agg', 'more']],
    [{ stdout: 'std' }, ['std']],
    [{ output: { lines: 2 } }, ['{', '  "lines": 2', '}']],
    [{ output: '', stdout: '' }, undefined],
  ])('reads the output of %j', (payload, output) => {
    const row = toDisplayEvent(stored('tool_use', payload));
    if (output) expect(row).toMatchObject({ output });
    else expect(row).not.toHaveProperty('output');
  });

  it('keeps the split lines of one stored payload between projections', () => {
    const event = stored('tool_use', { output: 'a\nb' });
    const first = toDisplayEvent(event) as Extract<AgentEvent, { kind: 'tool_use' }>;
    const second = toDisplayEvent(event) as Extract<AgentEvent, { kind: 'tool_use' }>;
    expect(second.output).toBe(first.output);
  });

  it.each([
    [{ exit_code: 1 }, true],
    [{ exit_code: 0 }, false],
    [{ exit_code: '1' }, false],
    [{ status: 'failed' }, true],
    [{ status: 'completed' }, false],
    [{ is_error: true }, true],
    [{ is_error: 'true' }, false],
    [{ native_tool_status: 'failed' }, true],
  ])('reads %j as failed: %j', (payload, failed) => {
    const row = toDisplayEvent(stored('tool_use', payload));
    if (failed) expect(row).toMatchObject({ outputIsError: true });
    else expect(row).not.toHaveProperty('outputIsError');
  });

  it('marks shortened output only when there is output', () => {
    expect(toDisplayEvent(stored('tool_use', { output: 'x', truncated: true }))).toMatchObject({
      outputTruncated: true,
    });
    expect(
      toDisplayEvent(stored('tool_use', { output: 'x', truncation_notice: 'cut' })),
    ).toMatchObject({ outputTruncated: true });
    expect(toDisplayEvent(stored('tool_use', { truncated: true }))).not.toHaveProperty(
      'outputTruncated',
    );
  });
});

describe('tool_result', () => {
  it('fills in a result that recorded nothing', () => {
    const empty = {
      kind: 'tool_result',
      text: '',
      toolUseId: undefined,
      isError: false,
      sourceEventId: 7,
    } as const;
    expectRow(stored('tool_result', {}), empty);
    expectRow(stored('tool_result', null), empty);
  });

  it('carries every recorded field', () => {
    expectRow(
      stored(
        'tool_result',
        {
          content: 'result text',
          output: 'ignored',
          tool_use_id: 'call-1',
          structured_output: null,
          exit_code: 1,
          agent_thread_id: 'thread-2',
          native_tool_status: 'cancelled',
          is_error: true,
          truncation_notice: 'cut',
        },
        AT,
      ),
      {
        kind: 'tool_result',
        text: 'result text',
        toolUseId: 'call-1',
        structuredOutput: null,
        exitCode: 1,
        parentToolUseId: 'thread-2',
        cancelled: true,
        isError: true,
        truncated: true,
        at: AT,
        sourceEventId: 7,
      },
    );
  });

  it.each([
    [
      { content: [{ type: 'text', text: 'hi' }] },
      '[\n  {\n    "type": "text",\n    "text": "hi"\n  }\n]',
    ],
    [{ output: 'out', aggregated_output: 'agg', text: 'text' }, 'out'],
    [{ aggregated_output: 'agg', text: 'text' }, 'agg'],
    [{ text: 'text', detail: 'detail' }, 'text'],
    [{ detail: 'detail' }, 'detail'],
    [{ content: '', output: null, text: 'text' }, 'text'],
  ])('reads the text of %j as %j', (payload, text) => {
    expect(toDisplayEvent(stored('tool_result', payload))).toMatchObject({ text });
  });

  it('keeps only a true is_error and a cancelled native status', () => {
    const row = toDisplayEvent(
      stored('tool_result', { is_error: 'yes', native_tool_status: 'failed' }),
    );
    expect(row).toMatchObject({ isError: false });
    expect(row).not.toHaveProperty('cancelled');
  });
});

describe('error', () => {
  it("says the agent stopped responding, without its server's internal requests", () => {
    const failure =
      'agent server failed: event stream lost: timed out; native abort failed: POST /session/ses_a/abort failed: timed out';
    const text = 'The agent stopped responding, so this response could not finish.';
    expectRow(stored('error', { text: failure }, AT), {
      kind: 'lifecycle',
      text,
      sourceEventId: 7,
    });
    // The turn's own row words the same stored reason through this.
    expect(ownerFailureMessage(failure)).toBe(text);
  });

  it("gives the owner's reading of the error", () => {
    expectRow(stored('error', { detail: 'sandbox failed: exit 137', text: 'ignored' }, AT), {
      kind: 'lifecycle',
      text: 'The sandbox failed while running this response.',
      sourceEventId: 7,
    });
    expectRow(stored('error', { text: 'Repository not found' }), {
      kind: 'lifecycle',
      text: 'Repository not found',
      sourceEventId: 7,
    });
  });

  it('says an error occurred when it recorded no text', () => {
    expectRow(stored('error', null), {
      kind: 'lifecycle',
      text: 'An error occurred',
      sourceEventId: 7,
    });
  });

  it('leaves diagnostic reasons out of what the owner reads', () => {
    expectRow(
      stored('error', {
        detail: 'agent reported an error: overloaded; [ede_diagnostic] result_type=user',
      }),
      {
        kind: 'lifecycle',
        text: 'overloaded',
        sourceEventId: 7,
      },
    );
  });

  it('marks diagnostics and failed-call counts as diagnostic', () => {
    expectRow(stored('error', { detail: '[ede_diagnostic] stop_reason=tool_use' }), {
      kind: 'lifecycle',
      text: '[ede_diagnostic] stop_reason=tool_use',
      diagnostic: true,
      sourceEventId: 7,
    });
    expectRow(stored('error', { detail: '2 tool calls failed' }), {
      kind: 'lifecycle',
      text: '2 tool calls failed',
      diagnostic: true,
      sourceEventId: 7,
    });
  });
});

describe('attempt_superseded', () => {
  it('gives the superseded milestone, whoever the payload names as owner', () => {
    const row = { kind: 'lifecycle', text: 'attempt_superseded', sourceEventId: 7 } as const;
    expectRow(stored('attempt_superseded', {}, AT), row);
    expectRow(stored('attempt_superseded', { parent_tool_use_id: 'task-1' }), row);
  });
});

describe('lifecycle', () => {
  it("drops a delegated agent's phases", () => {
    for (const owner of [{ parent_tool_use_id: 'task-1' }, { agent_thread_id: 'thread-2' }]) {
      expectRow(stored('lifecycle', { phase: 'result', ...owner }, AT), null);
      expectRow(stored('lifecycle', { phase: 'api_retry', attempt: 1, ...owner }, AT), null);
    }
  });

  it('gives a retry notice the numbers the CLI recorded', () => {
    expectRow(
      stored(
        'lifecycle',
        {
          phase: 'api_retry',
          attempt: 2,
          max_retries: 10,
          retry_delay_ms: 1500,
          error_status: 503,
        },
        AT,
      ),
      {
        kind: 'model_retry',
        attempt: 2,
        maxRetries: 10,
        delayMs: 1500,
        unavailable: true,
        at: AT,
        sourceEventId: 7,
      },
    );
    expectRow(
      stored('lifecycle', {
        phase: 'api_retry',
        attempt: 0,
        max_retries: 10,
        retry_delay_ms: -1,
        error_status: 529,
      }),
      { kind: 'model_retry', sourceEventId: 7 },
    );
    expectRow(stored('lifecycle', { phase: 'api_retry', attempt: 1, message: ' Overloaded\n' }), {
      kind: 'model_retry',
      attempt: 1,
      message: 'Overloaded',
      sourceEventId: 7,
    });
    expectRow(stored('lifecycle', { text: 'api_retry', attempt: 3, max_retries: 2 }), {
      kind: 'model_retry',
      attempt: 3,
      sourceEventId: 7,
    });
  });

  it.each([
    'started',
    'init',
    'system',
    'checked_out',
    'workspace_reused',
    'workspace_created',
    'setup',
    'workspace_preparing',
    'workspace_ready',
    'compact_boundary',
    'result',
    'cancelled_by_owner',
  ])('keeps the known phase %j with its time', (phase) => {
    expectRow(stored('lifecycle', { phase }, AT), {
      kind: 'lifecycle',
      text: phase,
      at: AT,
      sourceEventId: 7,
    });
    expectRow(stored('lifecycle', { text: phase }), {
      kind: 'lifecycle',
      text: phase,
      sourceEventId: 7,
    });
  });

  it.each([
    'lifecycle',
    'crashed',
    'background_task_ended',
    'Started',
    ' started',
    'attempt_superseded',
    '__proto__',
    'constructor',
    'toString',
  ])('drops the unknown phase %j', (phase) => {
    expectRow(stored('lifecycle', { phase }, AT), null);
  });

  it('drops a phase-less record', () => {
    expectRow(stored('lifecycle', null, AT), null);
    expectRow(stored('lifecycle', { phase: '', text: '' }, AT), null);
  });

  it('reads the phase before the text', () => {
    expectRow(stored('lifecycle', { phase: 'result', text: 'started' }), {
      kind: 'lifecycle',
      text: 'result',
      sourceEventId: 7,
    });
  });

  it('says how the workspace was checked out, reuse first', () => {
    expectRow(stored('lifecycle', { phase: 'checked_out', reused: true, temporary: true }, AT), {
      kind: 'lifecycle',
      text: 'workspace_reused',
      at: AT,
      sourceEventId: 7,
    });
    expectRow(stored('lifecycle', { phase: 'checked_out', temporary: true }, AT), {
      kind: 'lifecycle',
      text: 'workspace_created',
      at: AT,
      sourceEventId: 7,
    });
    expectRow(stored('lifecycle', { phase: 'checked_out', reused: 'yes', temporary: 1 }), {
      kind: 'lifecycle',
      text: 'checked_out',
      sourceEventId: 7,
    });
  });

  it('reports a usage limit that was reached or is near', () => {
    expectRow(stored('lifecycle', { phase: 'rate_limit', info: { status: 'rejected' } }, AT), {
      kind: 'lifecycle',
      text: 'Model usage limit reached',
      sourceEventId: 7,
    });
    expectRow(
      stored('lifecycle', { phase: 'rate_limit', info: { status: 'allowed_warning' } }, AT),
      { kind: 'lifecycle', text: 'Approaching model usage limit', sourceEventId: 7 },
    );
  });

  it.each([{ info: { status: 'allowed' } }, { info: null }, { info: 'rejected' }, {}])(
    'drops the usage-limit record %j',
    (fields) => {
      expectRow(stored('lifecycle', { phase: 'rate_limit', ...fields }, AT), null);
    },
  );

  it('keeps tool errors the turn went on from as a diagnostic', () => {
    expectRow(stored('lifecycle', { phase: 'shared_tool_errors_observed' }, AT), {
      kind: 'lifecycle',
      text: 'Some tools encountered errors',
      diagnostic: true,
      sourceEventId: 7,
    });
  });

  it('says what went wrong in the sandbox', () => {
    expectRow(stored('lifecycle', { phase: 'sandbox_incident', incident: 'out_of_memory' }, AT), {
      kind: 'lifecycle',
      text: 'The environment ran out of memory, and some processes were stopped.',
      sourceEventId: 7,
    });
    expectRow(stored('lifecycle', { phase: 'sandbox_incident' }), {
      kind: 'lifecycle',
      text: 'Something went wrong in the environment.',
      sourceEventId: 7,
    });
  });
});

describe('raw', () => {
  it('shows a reply preview piece as a streaming message', () => {
    expectRow(
      stored('raw', { protocol: 'reply-preview', preview_id: 'p1', delta: 'Hel', reset: true }, AT),
      { kind: 'message', text: 'Hel', sourceEventId: 7, previewId: 'p1', streaming: true },
    );
    expectRow(
      stored('raw', {
        protocol: 'reply-preview',
        preview_id: 'p1',
        delta: '',
        parent_tool_use_id: 'task-1',
      }),
      { kind: 'message', text: '', sourceEventId: 7, previewId: 'p1', streaming: true },
    );
  });

  it.each([
    null,
    {},
    { protocol: 'other', preview_id: 'p1', delta: 'x' },
    { protocol: 'reply-preview', delta: 'x' },
    { protocol: 'reply-preview', preview_id: 'p1' },
    { text: 'stdout line' },
  ])('drops the other raw record %j', (payload) => {
    expectRow(stored('raw', payload, AT), null);
  });
});
