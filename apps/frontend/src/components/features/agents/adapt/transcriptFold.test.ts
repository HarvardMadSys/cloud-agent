import { describe, expect, it } from 'vitest';

import type { AgentJobApi, AgentJobEventApi } from '@/lib/api/agents';

import { RUNNING_JOB } from '@/test/agentJobs';

import { displayEvents, subagentDisplayEvents, TranscriptFold } from './transcriptFold';

describe('subagentDisplayEvents', () => {
  const stored = (
    id: number,
    event_type: string,
    payload: Record<string, unknown>,
  ): AgentJobEventApi => ({ id, attempt_id: 1, seq: id, event_type, payload, created_at: null });

  it('reads one subagent’s records as its own conversation', () => {
    const events = [
      stored(1, 'tool_use', { id: 'delegate', name: 'Agent', input: { prompt: 'Review' } }),
      stored(2, 'thinking', { text: 'Looking at the tests', parent_tool_use_id: 'delegate' }),
      stored(3, 'tool_use', {
        id: 'child-read',
        name: 'Read',
        input: { file_path: 'a.ts' },
        parent_tool_use_id: 'delegate',
      }),
      stored(4, 'tool_result', {
        tool_use_id: 'child-read',
        content: 'file body',
        parent_tool_use_id: 'delegate',
      }),
      stored(5, 'message', { text: 'Tests pass', parent_tool_use_id: 'delegate' }),
      stored(6, 'lifecycle', { phase: 'result', parent_tool_use_id: 'delegate' }),
      stored(7, 'message', { text: 'Another agent', parent_tool_use_id: 'other' }),
      stored(8, 'message', { text: 'The main reply' }),
    ];
    const rows = subagentDisplayEvents(events, { callId: 'delegate', threads: [] });
    expect(rows.map((row) => row.kind)).toEqual(['thinking', 'tool_use', 'message']);
    expect(rows[1]).toMatchObject({ tool: 'Read', output: ['file body'], resultState: 'received' });
    expect(rows[1]).not.toHaveProperty('parentToolUseId');
    expect(rows[2]).toMatchObject({ kind: 'message', text: 'Tests pass' });
  });

  it('keeps a Codex thread apart from its siblings started by the same call', () => {
    const owned = (thread: string) => ({
      agent_thread_id: thread,
      parent_tool_use_id: 'call-spawn',
    });
    const events = [
      stored(1, 'message', { text: 'From the thread', ...owned('thread-1') }),
      stored(2, 'message', { text: 'From a sibling', ...owned('thread-2') }),
      // Recorded after a restart forgot which call started the thread.
      stored(3, 'message', { text: 'Thread only', agent_thread_id: 'thread-1' }),
    ];
    expect(
      subagentDisplayEvents(events, { callId: 'call-spawn', threads: ['thread-1'] }).map(
        (row) => row.kind === 'message' && row.text,
      ),
    ).toEqual(['From the thread', 'Thread only']);
    // Before the spawn returns its threads, the call is the only owner known.
    expect(
      subagentDisplayEvents(events, { callId: 'call-spawn', threads: [] }).map(
        (row) => row.kind === 'message' && row.text,
      ),
    ).toEqual(['From the thread', 'From a sibling']);
  });
});

describe('folding appended events', () => {
  const JOB: AgentJobApi = { ...RUNNING_JOB, id: 'job-1', runtime: 'codex' };
  const stored = (
    id: number,
    event_type: string,
    payload: Record<string, unknown>,
    attempt_id = 1,
  ): AgentJobEventApi => ({ id, attempt_id, seq: id, event_type, payload, created_at: null });
  const codex = (id: number, method: string, params: Record<string, unknown>) =>
    stored(id, 'raw', { protocol: 'codex-app-server', notification: { method, params } });

  /** Fold `before`, then `after` as an appended batch, and compare with the whole log. */
  function foldInTwo(before: AgentJobEventApi[], after: AgentJobEventApi[]) {
    const fold = new TranscriptFold(JOB);
    fold.append(before);
    const rowsBefore = [...fold.rows];
    return {
      appended: fold.append(after),
      rowsBefore,
      whole: displayEvents([...before, ...after], JOB),
    };
  }

  it('folds appended events into the rows already made, keeping the rows they leave alone', () => {
    const before = [
      stored(1, 'tool_use', { id: 'call-1', name: 'Bash', input: { command: 'ls' } }),
      stored(2, 'message', { text: 'Looking.' }),
      stored(3, 'raw', { protocol: 'reply-preview', preview_id: 'p', delta: 'Do' }),
    ];
    const after = [
      stored(4, 'tool_result', { tool_use_id: 'call-1', content: 'a.ts' }),
      stored(5, 'raw', { protocol: 'reply-preview', preview_id: 'p', delta: 'ne' }),
    ];
    const fold = new TranscriptFold(JOB);
    fold.append(before);
    const [call, message] = fold.rows;
    expect(fold.append(after)).not.toBeNull();
    expect(fold.rows).toEqual(displayEvents([...before, ...after], JOB));
    expect(fold.rows[0]).not.toBe(call);
    expect(fold.rows[1]).toBe(message);
    expect(fold.rows[2]).toMatchObject({ kind: 'message', text: 'Done', streaming: true });
  });

  it.each([
    [
      'a call recorded again after its results were',
      [
        stored(1, 'tool_use', { id: 'c', name: 'Bash', native_tool_request: true }),
        stored(2, 'tool_result', { tool_use_id: 'c', content: 'one' }),
        stored(3, 'tool_result', { tool_use_id: 'c', content: 'two' }),
      ],
      [stored(4, 'tool_use', { id: 'c', name: 'Bash', native_tool_request: true })],
    ],
    [
      'a second result for a call already answered',
      [
        stored(1, 'tool_use', { id: 'c', name: 'Bash' }),
        stored(2, 'tool_result', { tool_use_id: 'c', content: 'one' }),
      ],
      [stored(3, 'tool_result', { tool_use_id: 'c', content: 'two' })],
    ],
    [
      'a collaboration snapshot of a call that already started',
      [
        codex(1, 'item/started', {
          item: {
            type: 'collabAgentToolCall',
            id: 'spawn',
            tool: 'spawnAgent',
            status: 'inProgress',
          },
        }),
      ],
      [
        codex(2, 'item/updated', {
          item: { type: 'collabAgentToolCall', id: 'spawn', tool: 'spawnAgent', prompt: 'Review' },
        }),
      ],
    ],
    [
      'an attempt numbered before the ones already read',
      [stored(1, 'message', { text: 'Second attempt' }, 2)],
      [stored(2, 'message', { text: 'First attempt' }, 1)],
    ],
    [
      // Read whole, a log keys its calls, results and reasoning by event id.
      'an event read again',
      [stored(1, 'thinking', { text: 'Once' })],
      [stored(1, 'thinking', { text: 'Again' })],
    ],
  ])('asks for the whole log again after %s', (_case, before, after) => {
    const { appended, rowsBefore, whole } = foldInTwo(before, after);
    expect(appended).toBeNull();
    // Folded on, the batch would have read differently from the whole log.
    const naive = new TranscriptFold(JOB);
    naive.append(before);
    expect(rowsBefore).toEqual(naive.rows);
    expect(whole).not.toEqual([...rowsBefore, ...displayEvents(after, JOB)]);
  });
});

describe('folding answer pieces', () => {
  const JOB: AgentJobApi = {
    ...RUNNING_JOB,
    id: 'job-1',
    runtime: 'claude-code',
    state: 'succeeded',
  };
  const stored = (
    id: number,
    event_type: string,
    payload: Record<string, unknown>,
  ): AgentJobEventApi => ({ id, attempt_id: 1, seq: id, event_type, payload, created_at: null });
  const piece = (id: number, preview_id: string, delta: string, extra = {}) =>
    stored(id, 'raw', { protocol: 'reply-preview', preview_id, delta, ...extra });
  const answers = (rows: ReturnType<typeof displayEvents>) =>
    rows.flatMap((row) => (row.kind === 'message' ? [row.text] : []));

  // A Claude Code turn as an earlier host stored it: three answers, each
  // previewed and then completed, and after the turn's result, the tail each
  // preview's redactor still held back ("a" and "am" begin the sandbox's
  // placeholder credentials).
  const answered = [
    piece(1, 'msg_1:0', 'Let me look at the '),
    stored(2, 'message', { text: 'Let me look at the code.', preview_id: 'msg_1:0' }),
    stored(3, 'tool_use', { id: 'call_1', name: 'Read', input: { file_path: 'app.py' } }),
    stored(4, 'tool_result', { tool_use_id: 'call_1', content: 'print(1)' }),
    piece(5, 'msg_2:0', 'I am'),
    stored(6, 'message', { text: 'I am done reading.', preview_id: 'msg_2:0' }),
    piece(7, 'msg_3:0', 'It prints a'),
    stored(8, 'message', { text: 'It prints a number.', preview_id: 'msg_3:0' }),
    stored(9, 'lifecycle', { phase: 'result', text: 'It prints a number.' }),
  ];
  const tails = [piece(10, 'msg_1:0', 'a'), piece(11, 'msg_2:0', 'am'), piece(12, 'msg_3:0', 'a')];

  it('merges a piece that arrives after its complete message into that message', () => {
    const rows = displayEvents([...answered, ...tails], JOB);
    expect(answers(rows)).toEqual([
      'Let me look at the code.',
      'I am done reading.',
      'It prints a number.',
    ]);
    expect(rows.at(-1)).toMatchObject({ kind: 'lifecycle', text: 'result' });
    expect(rows).toEqual(displayEvents(answered, JOB));
  });

  it('merges such a piece when it is appended to a fold already made', () => {
    const fold = new TranscriptFold(JOB);
    fold.append(answered);
    const version = fold.version;
    expect(fold.append(tails)).not.toBeNull();
    expect(fold.version).toBe(version);
    expect(fold.rows).toEqual(displayEvents(answered, JOB));
  });

  it('still grows an answer that was never completed with its last piece', () => {
    // A turn stopped while the model wrote: the preview is all there is.
    const rows = displayEvents(
      [
        piece(1, 'msg_1:0', 'Half an answ'),
        stored(2, 'lifecycle', { phase: 'cancelled_by_owner' }),
        piece(3, 'msg_1:0', 'er'),
      ],
      JOB,
    );
    expect(rows.filter((row) => row.kind === 'message')).toEqual([
      expect.objectContaining({ text: 'Half an answer', streaming: true, sourceEventId: 1 }),
    ]);
  });

  it('shows a complete message that arrives after the result', () => {
    const rows = displayEvents(
      [...answered, ...tails, stored(13, 'message', { text: 'One more thing.' })],
      JOB,
    );
    expect(answers(rows).at(-1)).toBe('One more thing.');
  });

  it('starts no answer with a blank piece', () => {
    const rows = displayEvents([piece(1, 'msg_1:0', ''), piece(2, 'msg_1:0', ' ')], JOB);
    expect(rows).toEqual([]);
    const grown = displayEvents([piece(1, 'msg_1:0', ''), piece(2, 'msg_1:0', 'am here')], JOB);
    expect(grown).toEqual([
      expect.objectContaining({ kind: 'message', text: 'am here', sourceEventId: 2 }),
    ]);
  });
});
