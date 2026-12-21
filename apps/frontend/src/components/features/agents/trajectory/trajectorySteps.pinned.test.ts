// Every field of every step `buildTrajectoryStepsWhole` makes of a Claude Code
// turn, of answers streamed in pieces and of a job's own read. Between them
// and `trajectorySteps.pinnedCodex.test.ts` they reach each kind of record the
// build reads: prompts, answer pieces, native messages and their blocks, calls
// with their results and output, delegated agents, usage, lifecycle and
// protocol records. A change to how the steps are built must leave all of it
// as it is, including the order in which each step's fields were set.

import { describe, expect, it } from 'vitest';

import type { AgentJobEventApi, AgentThreadEventApi } from '@/lib/api/agents';
import { answerPiece, at, pinnedSteps, record, unlabelled } from '@/test/pinnedSteps';
import type { TurnContext } from './trajectorySteps';

const claudeTurn: AgentThreadEventApi[] = [
  record(1, 'lifecycle', {
    phase: 'started',
    runtime_version: '2.1.0',
    model: 'claude-test',
    harness: {
      tools: ['Bash', 'Read', ''],
      tools_truncated: true,
      mcp_servers: [{ name: 'docs', status: 'connected' }, { name: ' ' }, { status: 'failed' }],
      permission_mode: 'acceptEdits',
    },
  }),
  record(2, 'input', { text: 'Fix the build' }),
  record(3, 'thinking', { text: 'Reading the log', usage_id: 'msg_1' }),
  record(4, 'tool_use', {
    id: 't1',
    name: 'Bash',
    input: { command: 'npm run build' },
    usage_id: 'msg_1',
  }),
  record(5, 'message', { text: 'Running the build', usage_id: 'msg_1' }),
  record(6, 'tool_result', { tool_use_id: 't1', content: 'error TS2345', exit_code: 2 }),
  record(7, 'usage', {
    usage_id: 'msg_1',
    usage: { input_tokens: 1200, output_tokens: 80, cache_read_input_tokens: 1000 },
  }),
  record(8, 'tool_use', {
    id: 't2',
    name: 'Task',
    input: { prompt: 'Find it' },
    usage_id: 'msg_2',
  }),
  record(9, 'input', { text: 'Find it', parent_tool_use_id: 't2' }),
  record(10, 'message', {
    text: 'It is in parser.test.ts',
    usage_id: 'msg_sub',
    parent_tool_use_id: 't2',
  }),
  record(11, 'tool_use', {
    id: 't3',
    name: 'Read',
    input: { file_path: 'parser.test.ts' },
    usage_id: 'msg_sub',
    parent_tool_use_id: 't2',
  }),
  record(
    12,
    'tool_result',
    { tool_use_id: 't2', content: 'Found it', truncated: true },
    { created_at: null },
  ),
  record(13, 'usage', {
    usage_id: 'msg_1',
    usage_scope: 'attempt',
    usage: { output_tokens: 500 },
    parent_tool_use_id: 't2',
  }),
  record(14, 'tool_result', { tool_use_id: 'gone', content: 'a late answer' }),
  record(
    15,
    'tool_result',
    { output: 'an answer to no call', is_error: true },
    { created_at: null },
  ),
  record(16, 'message', { text: '  ', usage_id: 'msg_4' }),
  record(17, 'message', { text: 'One test fails.', usage_id: 'msg_3' }, { created_at: null }),
  record(18, 'usage', { usage_id: 'msg_unknown', usage: { output_tokens: 3 } }),
  record(19, 'lifecycle', { phase: 'failed', error: 'exit 1' }),
  record(20, 'lifecycle', { phase: 'result', status: 'error' }),
  record(21, 'error', { message: 'Turn failed' }),
  record(22, 'future_record', { text: 'A record no view knows' }, { created_at: null }),
  record(23, 'constructor', { text: 'A type that names a prototype member' }),
  record(24, 'message', { text: 'From another turn', usage_id: 'msg_5' }, { job_id: 'z' }),
  record(25, 'lifecycle', {
    phase: 'init',
    harness: { tools: 'Bash', mcp_servers: [{ name: 'docs', status: 1 }], permission_mode: 'plan' },
  }),
  record(26, 'lifecycle', { phase: 'init', harness: { tools: [], permission_mode: ' ' } }),
  record(27, 'thinking', { text: 'Then the tests', usage_id: 'msg_3' }),
];

const settled = { job_id: 'c', turn_no: 2 };
const running = { job_id: 'd', turn_no: 3 };

/** Answers of a settled turn and of a running one, and an earlier turn read after them. */
const answerTurns: AgentThreadEventApi[] = [
  answerPiece(1, 'p1', 'The fix ', settled),
  answerPiece(2, 'p1', 'is in ', settled),
  record(3, 'tool_use', { id: 't1', name: 'Edit', input: { file: 'parser.ts' } }, settled),
  answerPiece(4, 'p1', 'The fix is in parser.ts', settled, true),
  record(
    5,
    'message',
    { text: 'The fix is in parser.ts.', preview_id: 'p1', usage_id: 'msg_9' },
    settled,
  ),
  answerPiece(6, 'p1', '.', settled),
  record(7, 'thinking', { text: 'Next, the tests', usage_id: 'msg_10' }, settled),
  answerPiece(8, 'p2', 'Running', settled),
  answerPiece(9, 'p2', ' tests', settled),
  record(
    10,
    'message',
    { text: 'Running tests now.', preview_id: 'p2', usage_id: 'msg_10' },
    settled,
  ),
  record(11, 'message', { text: 'Done.', preview_id: 'p3' }, settled),
  answerPiece(12, 'p4', 'Still writing', settled),
  record(13, 'tool_use', { id: 't2', name: 'Bash', input: { command: 'make' } }, running),
  answerPiece(14, 'p5', 'Live', running),
  answerPiece(15, 'p5', ' still', running),
  record(16, 'message', { text: 'Earlier turn', usage_id: 'msg_0' }, { job_id: 'c0' }),
];

const jobRead: AgentJobEventApi[] = [
  record(1, 'input', { text: 'Rename it', truncated: true }, { created_at: null }),
  record(2, 'message', { text: 'Renamed.', usage_id: 'm' }),
  record(3, 'usage', { usage_id: 'm', input_tokens: 10, output_tokens: 5 }),
  record(4, 'usage', {
    usage_id: 'm',
    input_tokens: 12,
    output_tokens: 7,
    reasoning_output_tokens: 2,
    content_tokens: 5,
    cache_write_tokens: 4,
  }),
  record(5, 'tool_use', { id: 'x', name: 'Bash', input: { command: 'git mv' }, usage_id: 'm' }),
].map(unlabelled);

describe('buildTrajectoryStepsWhole, field by field', () => {
  it('reads a Claude Code turn with its prompt, calls, delegated agent and lifecycle', () => {
    const context: TurnContext = {
      isAttemptActive: () => false,
      inputs: [
        { jobId: 'a', turnNo: 1, text: 'Fix the build', at: at(0) },
        { jobId: 'q', turnNo: 2, text: 'Then run the tests', at: null },
      ],
    };
    expect(pinnedSteps(claudeTurn, context)).toEqual(CLAUDE_TURN);
  });

  it('reads answers streamed in pieces, and the messages that complete them', () => {
    const context: TurnContext = { isAttemptActive: (jobId) => jobId === 'd' };
    expect(pinnedSteps(answerTurns, context)).toEqual(ANSWER_TURNS);
  });

  it("labels a job's own read with its one prompt, and reads it alone without one", () => {
    const context: TurnContext = {
      isAttemptActive: () => false,
      inputs: [{ jobId: 'j', turnNo: 3, text: 'Rename the module', at: at(0) }],
    };
    expect(pinnedSteps(jobRead, context)).toEqual(JOB_READ);
    expect(pinnedSteps(jobRead)).toEqual(JOB_READ_ALONE);
  });
});

// What each log reads as today.

const CLAUDE_TURN = [
  {
    key: 'user:a',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail inputText at isError status truncated timing',
    where: { kind: 'user', jobId: 'a', turnNo: 1, attemptId: 0, stepNo: 1, anchorEventId: 0 },
    shown: {
      lane: 'input',
      actor: 'user',
      label: 'User message',
      labelKey: 'user',
      at: '2026-08-19T10:00:00.000Z',
    },
    state: { status: 'recorded', isError: false, truncated: false },
    detail: 'Fix the build',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [2],
    inputText: 'Fix the build',
  },
  {
    key: 'event:a:1:1',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing harness diagnostic',
    where: { kind: 'event', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 0, anchorEventId: 1 },
    shown: { lane: 'other', actor: 'runtime', label: 'started', at: '2026-08-19T10:00:01.000Z' },
    state: { status: 'recorded', isError: false, truncated: false },
    detail:
      '{"phase":"started","runtime_version":"2.1.0","model":"claude-test","harness":{"tools":["Bash","Read",""],"tools_truncated":true,"mcp_servers":[{"name":"docs","…',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [1],
    harness: {
      runtimeVersion: '2.1.0',
      model: 'claude-test',
      permissionMode: 'acceptEdits',
      tools: ['Bash', 'Read'],
      toolsTruncated: true,
      mcpServers: [{ name: 'docs', status: 'connected' }],
    },
    diagnostic: true,
  },
  {
    key: 'assistant:a:1:msg_1',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing nativeMessageId blocks toolKeys usage',
    where: { kind: 'assistant', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 2, anchorEventId: 3 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: '2026-08-19T10:00:03.000Z',
    },
    state: { status: 'completed', isError: false, truncated: false },
    detail: 'Running the build',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [3, 4, 5, 7],
    nativeMessageId: 'msg_1',
    blocks: [
      { type: 'thinking', text: 'Reading the log' },
      { type: 'text', text: 'Running the build' },
    ],
    toolKeys: ['tool:a:1:t1'],
    usage: {
      outputTokens: 80,
      inputTokens: 1200,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: 1000,
      cacheWriteTokens: null,
    },
  },
  {
    key: 'tool:a:1:t1',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing callId toolName payloadValue result parentKey',
    where: { kind: 'tool', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 3, anchorEventId: 4 },
    shown: { lane: 'tools', actor: 'tool', label: 'Bash', at: '2026-08-19T10:00:04.000Z' },
    state: { status: 'failed', isError: false, truncated: false },
    detail: '{"command":"npm run build"}',
    timing: {
      source: 'session_timestamps',
      startedAt: '2026-08-19T10:00:04.000Z',
      finishedAt: '2026-08-19T10:00:06.000Z',
      durationMs: 2000,
    },
    sourceEvents: [4, 6],
    callId: 't1',
    toolName: 'Bash',
    payloadValue: { command: 'npm run build' },
    result: { text: 'error TS2345', isError: true, exitCode: 2, eventIds: [6] },
    parentKey: 'assistant:a:1:msg_1',
  },
  {
    key: 'assistant:a:1:msg_2',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing nativeMessageId blocks toolKeys usage',
    where: { kind: 'assistant', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 4, anchorEventId: 8 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: '2026-08-19T10:00:08.000Z',
    },
    state: { status: 'recorded', isError: false, truncated: false },
    detail: '',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [8],
    nativeMessageId: 'msg_2',
    blocks: [],
    toolKeys: ['tool:a:1:t2'],
    usage: {
      outputTokens: null,
      inputTokens: null,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
    },
  },
  {
    key: 'tool:a:1:t2',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing callId toolName payloadValue result parentKey delegatedKeys',
    where: { kind: 'tool', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 5, anchorEventId: 8 },
    shown: { lane: 'tools', actor: 'tool', label: 'Task', at: '2026-08-19T10:00:08.000Z' },
    state: { status: 'completed', isError: false, truncated: true },
    detail: '{"prompt":"Find it"}',
    timing: {
      source: 'session_timestamps',
      startedAt: '2026-08-19T10:00:08.000Z',
      finishedAt: null,
      durationMs: null,
    },
    sourceEvents: [8, 12],
    callId: 't2',
    toolName: 'Task',
    payloadValue: { prompt: 'Find it' },
    result: { text: 'Found it', isError: false, exitCode: null, eventIds: [12] },
    parentKey: 'assistant:a:1:msg_2',
    delegatedKeys: ['assistant:a:1:msg_sub', 'tool:a:1:t3'],
  },
  {
    key: 'assistant:a:1:msg_sub',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing nativeMessageId blocks toolKeys delegationParentKey usage',
    where: { kind: 'assistant', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 6, anchorEventId: 10 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Subagent message',
      labelKey: 'subagent',
      at: '2026-08-19T10:00:10.000Z',
    },
    state: { status: 'completed', isError: false, truncated: false },
    detail: 'It is in parser.test.ts',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [10, 11],
    nativeMessageId: 'msg_sub',
    blocks: [{ type: 'text', text: 'It is in parser.test.ts' }],
    toolKeys: ['tool:a:1:t3'],
    delegationParentKey: 'tool:a:1:t2',
    usage: {
      outputTokens: null,
      inputTokens: null,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
    },
  },
  {
    key: 'tool:a:1:t3',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing callId toolName payloadValue parentKey delegationParentKey',
    where: { kind: 'tool', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 7, anchorEventId: 11 },
    shown: { lane: 'tools', actor: 'tool', label: 'Read', at: '2026-08-19T10:00:11.000Z' },
    state: { status: 'not_recorded', isError: false, truncated: false },
    detail: '{"file_path":"parser.test.ts"}',
    timing: {
      source: null,
      startedAt: '2026-08-19T10:00:11.000Z',
      finishedAt: null,
      durationMs: null,
    },
    sourceEvents: [11],
    callId: 't3',
    toolName: 'Read',
    payloadValue: { file_path: 'parser.test.ts' },
    parentKey: 'assistant:a:1:msg_sub',
    delegationParentKey: 'tool:a:1:t2',
  },
  {
    key: 'event:a:1:13',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing diagnostic',
    where: { kind: 'event', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 0, anchorEventId: 13 },
    shown: { lane: 'other', actor: 'runtime', label: 'usage', at: '2026-08-19T10:00:13.000Z' },
    state: { status: 'recorded', isError: false, truncated: false },
    detail:
      '{"usage_id":"msg_1","usage_scope":"attempt","usage":{"output_tokens":500},"parent_tool_use_id":"t2"}',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [13],
    diagnostic: true,
  },
  {
    key: 'tool-result:a:1:14',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing callId result',
    where: { kind: 'tool', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 8, anchorEventId: 14 },
    shown: {
      lane: 'tools',
      actor: 'tool',
      label: 'Tool result',
      labelKey: 'toolResult',
      at: '2026-08-19T10:00:14.000Z',
    },
    state: { status: 'recorded', isError: false, truncated: false },
    detail: 'a late answer',
    timing: {
      source: 'session_timestamps',
      startedAt: null,
      finishedAt: '2026-08-19T10:00:14.000Z',
      durationMs: null,
    },
    sourceEvents: [14],
    callId: 'gone',
    result: { text: 'a late answer', isError: false, exitCode: null, eventIds: [14] },
  },
  {
    key: 'tool-result:a:1:15',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing result',
    where: { kind: 'tool', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 9, anchorEventId: 15 },
    shown: { lane: 'tools', actor: 'tool', label: 'Tool result', labelKey: 'toolResult', at: null },
    state: { status: 'recorded', isError: true, truncated: false },
    detail: 'an answer to no call',
    timing: { source: 'session_timestamps', startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [15],
    result: { text: 'an answer to no call', isError: true, exitCode: null, eventIds: [15] },
  },
  {
    key: 'assistant:a:1:msg_4',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing nativeMessageId blocks toolKeys diagnostic usage',
    where: { kind: 'assistant', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 0, anchorEventId: 16 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Empty assistant record',
      labelKey: 'emptyAssistant',
      at: '2026-08-19T10:00:16.000Z',
    },
    state: { status: 'completed', isError: false, truncated: false },
    detail: '',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [16],
    nativeMessageId: 'msg_4',
    blocks: [{ type: 'text', text: '  ' }],
    toolKeys: [],
    diagnostic: true,
    usage: {
      outputTokens: null,
      inputTokens: null,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
    },
  },
  {
    key: 'assistant:a:1:msg_3',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing nativeMessageId blocks toolKeys usage',
    where: {
      kind: 'assistant',
      jobId: 'a',
      turnNo: 1,
      attemptId: 1,
      stepNo: 10,
      anchorEventId: 17,
    },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: null,
    },
    state: { status: 'completed', isError: false, truncated: false },
    detail: 'One test fails.',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [17, 27],
    nativeMessageId: 'msg_3',
    blocks: [
      { type: 'text', text: 'One test fails.' },
      { type: 'thinking', text: 'Then the tests' },
    ],
    toolKeys: [],
    usage: {
      outputTokens: null,
      inputTokens: null,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
    },
  },
  {
    key: 'event:a:1:18',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing diagnostic',
    where: { kind: 'event', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 0, anchorEventId: 18 },
    shown: { lane: 'other', actor: 'runtime', label: 'usage', at: '2026-08-19T10:00:18.000Z' },
    state: { status: 'recorded', isError: false, truncated: false },
    detail: '{"usage_id":"msg_unknown","usage":{"output_tokens":3}}',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [18],
    diagnostic: true,
  },
  {
    key: 'event:a:1:19',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing',
    where: { kind: 'event', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 11, anchorEventId: 19 },
    shown: { lane: 'other', actor: 'runtime', label: 'failed', at: '2026-08-19T10:00:19.000Z' },
    state: { status: 'failed', isError: true, truncated: false },
    detail: '{"phase":"failed","error":"exit 1"}',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [19],
  },
  {
    key: 'event:a:1:20',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing',
    where: { kind: 'event', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 12, anchorEventId: 20 },
    shown: { lane: 'other', actor: 'runtime', label: 'result', at: '2026-08-19T10:00:20.000Z' },
    state: { status: 'failed', isError: true, truncated: false },
    detail: '{"phase":"result","status":"error"}',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [20],
  },
  {
    key: 'event:a:1:21',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing',
    where: { kind: 'event', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 13, anchorEventId: 21 },
    shown: { lane: 'other', actor: 'runtime', label: 'error', at: '2026-08-19T10:00:21.000Z' },
    state: { status: 'failed', isError: true, truncated: false },
    detail: '{"message":"Turn failed"}',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [21],
  },
  {
    key: 'event:a:1:22',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing',
    where: { kind: 'event', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 14, anchorEventId: 22 },
    shown: { lane: 'other', actor: 'runtime', label: 'future_record', at: null },
    state: { status: 'recorded', isError: false, truncated: false },
    detail: 'A record no view knows',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [22],
  },
  {
    key: 'event:a:1:23',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing',
    where: { kind: 'event', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 15, anchorEventId: 23 },
    shown: {
      lane: 'other',
      actor: 'runtime',
      label: 'constructor',
      at: '2026-08-19T10:00:23.000Z',
    },
    state: { status: 'recorded', isError: false, truncated: false },
    detail: 'A type that names a prototype member',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [23],
  },
  {
    key: 'assistant:z:1:msg_5',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing nativeMessageId blocks toolKeys usage',
    where: { kind: 'assistant', jobId: 'z', turnNo: 1, attemptId: 1, stepNo: 1, anchorEventId: 24 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: '2026-08-19T10:00:24.000Z',
    },
    state: { status: 'completed', isError: false, truncated: false },
    detail: 'From another turn',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [24],
    nativeMessageId: 'msg_5',
    blocks: [{ type: 'text', text: 'From another turn' }],
    toolKeys: [],
    usage: {
      outputTokens: null,
      inputTokens: null,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
    },
  },
  {
    key: 'event:a:1:25',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing harness diagnostic',
    where: { kind: 'event', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 0, anchorEventId: 25 },
    shown: { lane: 'other', actor: 'runtime', label: 'init', at: '2026-08-19T10:00:25.000Z' },
    state: { status: 'recorded', isError: false, truncated: false },
    detail:
      '{"phase":"init","harness":{"tools":"Bash","mcp_servers":[{"name":"docs","status":1}],"permission_mode":"plan"}}',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [25],
    harness: {
      runtimeVersion: null,
      model: null,
      permissionMode: 'plan',
      tools: [],
      toolsTruncated: false,
      mcpServers: [{ name: 'docs', status: null }],
    },
    diagnostic: true,
  },
  {
    key: 'event:a:1:26',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing diagnostic',
    where: { kind: 'event', jobId: 'a', turnNo: 1, attemptId: 1, stepNo: 0, anchorEventId: 26 },
    shown: { lane: 'other', actor: 'runtime', label: 'init', at: '2026-08-19T10:00:26.000Z' },
    state: { status: 'recorded', isError: false, truncated: false },
    detail: '{"phase":"init","harness":{"tools":[],"permission_mode":" "}}',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [26],
    diagnostic: true,
  },
  {
    key: 'user:q',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail inputText at isError status truncated timing',
    where: { kind: 'user', jobId: 'q', turnNo: 2, attemptId: 0, stepNo: 1, anchorEventId: 0 },
    shown: { lane: 'input', actor: 'user', label: 'User message', labelKey: 'user', at: null },
    state: { status: 'recorded', isError: false, truncated: false },
    detail: 'Then run the tests',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [],
    inputText: 'Then run the tests',
  },
];

const ANSWER_TURNS = [
  {
    key: 'assistant:c0:1:msg_0',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing nativeMessageId blocks toolKeys usage',
    where: {
      kind: 'assistant',
      jobId: 'c0',
      turnNo: 1,
      attemptId: 1,
      stepNo: 1,
      anchorEventId: 16,
    },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: '2026-08-19T10:00:16.000Z',
    },
    state: { status: 'completed', isError: false, truncated: false },
    detail: 'Earlier turn',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [16],
    nativeMessageId: 'msg_0',
    blocks: [{ type: 'text', text: 'Earlier turn' }],
    toolKeys: [],
    usage: {
      outputTokens: null,
      inputTokens: null,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
    },
  },
  {
    key: 'assistant:c:1:msg_9',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing nativeMessageId blocks toolKeys usage',
    where: { kind: 'assistant', jobId: 'c', turnNo: 2, attemptId: 1, stepNo: 1, anchorEventId: 5 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: '2026-08-19T10:00:05.000Z',
    },
    state: { status: 'completed', isError: false, truncated: false },
    detail: 'The fix is in parser.ts.',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [1, 2, 4, 5, 6],
    nativeMessageId: 'msg_9',
    blocks: [{ type: 'text', text: 'The fix is in parser.ts.' }],
    toolKeys: [],
    usage: {
      outputTokens: null,
      inputTokens: null,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
    },
  },
  {
    key: 'tool:c:1:t1',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing callId toolName payloadValue',
    where: { kind: 'tool', jobId: 'c', turnNo: 2, attemptId: 1, stepNo: 2, anchorEventId: 3 },
    shown: { lane: 'tools', actor: 'tool', label: 'Edit', at: '2026-08-19T10:00:03.000Z' },
    state: { status: 'not_recorded', isError: false, truncated: false },
    detail: '{"file":"parser.ts"}',
    timing: {
      source: null,
      startedAt: '2026-08-19T10:00:03.000Z',
      finishedAt: null,
      durationMs: null,
    },
    sourceEvents: [3],
    callId: 't1',
    toolName: 'Edit',
    payloadValue: { file: 'parser.ts' },
  },
  {
    key: 'assistant:c:1:msg_10',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing nativeMessageId blocks toolKeys usage',
    where: { kind: 'assistant', jobId: 'c', turnNo: 2, attemptId: 1, stepNo: 3, anchorEventId: 7 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: '2026-08-19T10:00:07.000Z',
    },
    state: { status: 'completed', isError: false, truncated: false },
    detail: 'Running tests now.',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [7, 8, 9, 10],
    nativeMessageId: 'msg_10',
    blocks: [
      { type: 'thinking', text: 'Next, the tests' },
      { type: 'text', text: 'Running tests now.' },
    ],
    toolKeys: [],
    usage: {
      outputTokens: null,
      inputTokens: null,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
    },
  },
  {
    key: 'assistant:c:1:event:11',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing blocks toolKeys usage',
    where: { kind: 'assistant', jobId: 'c', turnNo: 2, attemptId: 1, stepNo: 4, anchorEventId: 11 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: '2026-08-19T10:00:11.000Z',
    },
    state: { status: 'completed', isError: false, truncated: false },
    detail: 'Done.',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [11],
    blocks: [{ type: 'text', text: 'Done.' }],
    toolKeys: [],
    usage: {
      outputTokens: null,
      inputTokens: null,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
    },
  },
  {
    key: 'preview:c:1:p4',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing streaming blocks toolKeys usage',
    where: { kind: 'assistant', jobId: 'c', turnNo: 2, attemptId: 1, stepNo: 5, anchorEventId: 12 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: '2026-08-19T10:00:12.000Z',
    },
    state: { status: 'recorded', isError: false, truncated: false },
    detail: 'Still writing',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [12],
    streaming: false,
    blocks: [{ type: 'text', text: 'Still writing', channel: 'summary' }],
    toolKeys: [],
    usage: {
      outputTokens: null,
      inputTokens: null,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
    },
  },
  {
    key: 'tool:d:1:t2',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing callId toolName payloadValue',
    where: { kind: 'tool', jobId: 'd', turnNo: 3, attemptId: 1, stepNo: 1, anchorEventId: 13 },
    shown: { lane: 'tools', actor: 'tool', label: 'Bash', at: '2026-08-19T10:00:13.000Z' },
    state: { status: 'waiting', isError: false, truncated: false },
    detail: '{"command":"make"}',
    timing: {
      source: null,
      startedAt: '2026-08-19T10:00:13.000Z',
      finishedAt: null,
      durationMs: null,
    },
    sourceEvents: [13],
    callId: 't2',
    toolName: 'Bash',
    payloadValue: { command: 'make' },
  },
  {
    key: 'preview:d:1:p5',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing streaming blocks toolKeys usage',
    where: { kind: 'assistant', jobId: 'd', turnNo: 3, attemptId: 1, stepNo: 2, anchorEventId: 14 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: '2026-08-19T10:00:14.000Z',
    },
    state: { status: 'waiting', isError: false, truncated: false },
    detail: 'Live still',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [14, 15],
    streaming: true,
    blocks: [{ type: 'text', text: 'Live still', channel: 'summary' }],
    toolKeys: [],
    usage: {
      outputTokens: null,
      inputTokens: null,
      reasoningTokens: null,
      contentTokens: null,
      cacheReadTokens: null,
      cacheWriteTokens: null,
    },
  },
];

const JOB_READ = [
  {
    key: 'user:j',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail inputText at isError status truncated timing',
    where: { kind: 'user', jobId: 'j', turnNo: 3, attemptId: 0, stepNo: 1, anchorEventId: 0 },
    shown: {
      lane: 'input',
      actor: 'user',
      label: 'User message',
      labelKey: 'user',
      at: '2026-08-19T10:00:00.000Z',
    },
    state: { status: 'recorded', isError: false, truncated: true },
    detail: 'Rename the module',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [1],
    inputText: 'Rename the module',
  },
  {
    key: 'assistant:j:1:m',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing nativeMessageId blocks toolKeys usage',
    where: { kind: 'assistant', jobId: 'j', turnNo: 3, attemptId: 1, stepNo: 2, anchorEventId: 2 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: '2026-08-19T10:00:02.000Z',
    },
    state: { status: 'completed', isError: false, truncated: false },
    detail: 'Renamed.',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [2, 5, 4, 3],
    nativeMessageId: 'm',
    blocks: [{ type: 'text', text: 'Renamed.' }],
    toolKeys: ['tool:j:1:x'],
    usage: {
      outputTokens: 7,
      inputTokens: 12,
      reasoningTokens: 2,
      contentTokens: 5,
      cacheReadTokens: null,
      cacheWriteTokens: 4,
    },
  },
  {
    key: 'tool:j:1:x',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing callId toolName payloadValue parentKey',
    where: { kind: 'tool', jobId: 'j', turnNo: 3, attemptId: 1, stepNo: 3, anchorEventId: 5 },
    shown: { lane: 'tools', actor: 'tool', label: 'Bash', at: '2026-08-19T10:00:05.000Z' },
    state: { status: 'not_recorded', isError: false, truncated: false },
    detail: '{"command":"git mv"}',
    timing: {
      source: null,
      startedAt: '2026-08-19T10:00:05.000Z',
      finishedAt: null,
      durationMs: null,
    },
    sourceEvents: [5],
    callId: 'x',
    toolName: 'Bash',
    payloadValue: { command: 'git mv' },
    parentKey: 'assistant:j:1:m',
  },
];

const JOB_READ_ALONE = [
  {
    key: 'user:attempt:1',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail inputText at isError status truncated timing',
    where: { kind: 'user', jobId: '', turnNo: 1, attemptId: 1, stepNo: 1, anchorEventId: 1 },
    shown: { lane: 'input', actor: 'user', label: 'User message', labelKey: 'user', at: null },
    state: { status: 'recorded', isError: false, truncated: true },
    detail: 'Rename it',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [1],
    inputText: 'Rename it',
  },
  {
    key: 'assistant::1:m',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label labelKey detail at isError status truncated timing nativeMessageId blocks toolKeys usage',
    where: { kind: 'assistant', jobId: '', turnNo: 1, attemptId: 1, stepNo: 2, anchorEventId: 2 },
    shown: {
      lane: 'model',
      actor: 'assistant',
      label: 'Assistant message',
      labelKey: 'assistant',
      at: '2026-08-19T10:00:02.000Z',
    },
    state: { status: 'completed', isError: false, truncated: false },
    detail: 'Renamed.',
    timing: { source: null, startedAt: null, finishedAt: null, durationMs: null },
    sourceEvents: [2, 5, 4, 3],
    nativeMessageId: 'm',
    blocks: [{ type: 'text', text: 'Renamed.' }],
    toolKeys: ['tool::1:x'],
    usage: {
      outputTokens: 7,
      inputTokens: 12,
      reasoningTokens: 2,
      contentTokens: 5,
      cacheReadTokens: null,
      cacheWriteTokens: 4,
    },
  },
  {
    key: 'tool::1:x',
    order:
      'key kind jobId turnNo attemptId stepNo anchorEventId sourceEvents lane actor label detail at isError status truncated timing callId toolName payloadValue parentKey',
    where: { kind: 'tool', jobId: '', turnNo: 1, attemptId: 1, stepNo: 3, anchorEventId: 5 },
    shown: { lane: 'tools', actor: 'tool', label: 'Bash', at: '2026-08-19T10:00:05.000Z' },
    state: { status: 'not_recorded', isError: false, truncated: false },
    detail: '{"command":"git mv"}',
    timing: {
      source: null,
      startedAt: '2026-08-19T10:00:05.000Z',
      finishedAt: null,
      durationMs: null,
    },
    sourceEvents: [5],
    callId: 'x',
    toolName: 'Bash',
    payloadValue: { command: 'git mv' },
    parentKey: 'assistant::1:m',
  },
];
