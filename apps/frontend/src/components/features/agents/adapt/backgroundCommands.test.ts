import { describe, expect, it } from 'vitest';

import type { AgentJobEventApi } from '@/lib/api/agents';

import { backgroundCommandsWithoutEnd } from './backgroundCommands';
import { displayEvents, TranscriptFold } from './transcriptFold';

// Stored events as the host records Claude Code 2.1.337's stream (`runtimes/claude/adapter.py`).

let nextId = 0;
function stored(
  event_type: string,
  payload: Record<string, unknown>,
  attempt_id = 1,
): AgentJobEventApi {
  nextId += 1;
  return { id: nextId, attempt_id, seq: nextId, event_type, payload, created_at: null };
}

const LOOP = 'for i in $(seq 1 20); do echo "tick $i"; sleep 30; done';
const OUTPUT = '/tmp/claude-11001/-workspace/7c1d2e9a-0f4b-4c55-9a51-3be0c7d2a611/tasks';

function bash(id: string, command: string, input: Record<string, unknown> = {}, attempt = 1) {
  return stored('tool_use', { name: 'Bash', id, input: { command, ...input } }, attempt);
}

/** `Bash` with `run_in_background`, answered as 2.1.334 and later answer it. */
function startedInBackground(id: string, taskId: string, command: string, attempt = 1) {
  const path = `${OUTPUT}/${taskId}.output`;
  return [
    bash(
      id,
      command,
      { description: 'Run it in the background', run_in_background: true },
      attempt,
    ),
    stored(
      'tool_result',
      {
        tool_use_id: id,
        is_error: false,
        content:
          `Command running in background with ID: ${taskId}. Output is being written to: ${path} ` +
          'You will be notified when it completes — do not poll that file or sleep while waiting.',
        structured_output: {
          stdout: '',
          stderr: '',
          interrupted: false,
          isImage: false,
          noOutputExpected: false,
          backgroundTaskId: taskId,
          backgroundOutputPath: path,
        },
      },
      attempt,
    ),
  ];
}

function ended(taskId: string, toolUseId: string, status = 'completed', attempt = 1) {
  return stored(
    'lifecycle',
    { phase: 'background_task_ended', task_id: taskId, status, tool_use_id: toolUseId },
    attempt,
  );
}

function call(
  name: string,
  id: string,
  input: Record<string, unknown>,
  result: unknown,
  attempt = 1,
) {
  return [
    stored('tool_use', { name, id, input }, attempt),
    stored(
      'tool_result',
      {
        tool_use_id: id,
        is_error: false,
        content: JSON.stringify(result),
        structured_output: result,
      },
      attempt,
    ),
  ];
}

const say = (text: string) => stored('message', { text });
const result = () => stored('lifecycle', { phase: 'result', text: '' });

function leftInBackground(events: AgentJobEventApi[]) {
  return backgroundCommandsWithoutEnd(displayEvents(events));
}

describe('commands a turn left in the background', () => {
  it('lists a loop the agent started in the background and then ended its turn on', () => {
    expect(
      leftInBackground([
        ...startedInBackground('toolu_loop', 'bq7m2x4k1', LOOP),
        say("The loop is running in the background. I'll say “done” when it finishes."),
        result(),
      ]),
    ).toEqual([{ taskId: 'bq7m2x4k1', command: LOOP, outputPath: `${OUTPUT}/bq7m2x4k1.output` }]);
  });

  it('leaves out a command whose end the host recorded in the turn', () => {
    expect(
      leftInBackground([
        ...startedInBackground('toolu_tests', 'b1', 'npm test'),
        ...startedInBackground('toolu_loop', 'b2', LOOP),
        ended('b1', 'toolu_tests'),
        say('The tests pass; the loop keeps going.'),
        result(),
      ]).map((command) => command.taskId),
    ).toEqual(['b2']);
  });

  it('leaves out a command whose end was recorded before its result was', () => {
    const [launch, answer] = startedInBackground('toolu_echo', 'b3', 'echo hi');
    expect(leftInBackground([launch, ended('b3', 'toolu_echo'), answer, result()])).toEqual([]);
  });

  it('marks the call with how its task ended, without a row of its own', () => {
    const rows = displayEvents([
      ...startedInBackground('toolu_tests', 'b1', 'npm test'),
      ended('b1', 'toolu_tests', 'failed'),
      result(),
    ]);
    expect(rows.map((row) => row.kind)).toEqual(['tool_use', 'lifecycle']);
    expect(rows[0]).toMatchObject({ kind: 'tool_use', tool: 'Bash', backgroundEnd: 'failed' });
  });

  it('marks a call already folded when its end streams in later', () => {
    const fold = new TranscriptFold();
    fold.append(startedInBackground('toolu_loop', 'b2', LOOP));
    expect(backgroundCommandsWithoutEnd(fold.rows)).toHaveLength(1);
    const version = fold.version;
    fold.append([ended('b2', 'toolu_loop', 'killed')]);
    expect(fold.version).toBeGreaterThan(version);
    expect(fold.rows[0]).toMatchObject({ backgroundEnd: 'killed' });
    expect(backgroundCommandsWithoutEnd(fold.rows)).toEqual([]);
  });

  it('keeps a command when only another attempt recorded an end under its task id', () => {
    const rows = displayEvents([
      ...startedInBackground('toolu_loop', 'b2', LOOP, 1),
      ended('b2', 'toolu_other', 'completed', 2),
      result(),
    ]);
    expect(rows[0]).toMatchObject({ kind: 'tool_use', attemptNo: 1 });
    expect(rows[0]).not.toHaveProperty('backgroundEnd');
    expect(backgroundCommandsWithoutEnd(rows).map((command) => command.taskId)).toEqual(['b2']);
  });

  it('does not mark a later attempt’s call with an end an earlier attempt recorded first', () => {
    const rows = displayEvents([
      ended('b2', 'toolu_first', 'killed', 1),
      ...startedInBackground('toolu_loop', 'b2', LOOP, 2),
      result(),
    ]);
    expect(rows.find((row) => row.kind === 'tool_use')).not.toHaveProperty('backgroundEnd');
    expect(backgroundCommandsWithoutEnd(rows).map((command) => command.taskId)).toEqual(['b2']);
  });

  it('keeps a command when only another attempt stopped a task under its id', () => {
    expect(
      leftInBackground([
        ...startedInBackground('toolu_loop', 'b2', LOOP, 1),
        ...call('TaskStop', 'toolu_stop', { task_id: 'b2' }, { task_id: 'b2' }, 2),
        result(),
      ]).map((command) => command.taskId),
    ).toEqual(['b2']);
  });

  it('leaves out a command the agent stopped with TaskStop', () => {
    expect(
      leftInBackground([
        ...startedInBackground('toolu_loop', 'b2', LOOP),
        ...call(
          'TaskStop',
          'toolu_stop',
          { task_id: 'b2' },
          {
            message: `Successfully stopped task: b2 (${LOOP})`,
            task_id: 'b2',
            task_type: 'local_bash',
            command: LOOP,
          },
        ),
        result(),
      ]),
    ).toEqual([]);
  });

  it('keeps a command whose stop failed', () => {
    expect(
      leftInBackground([
        ...startedInBackground('toolu_loop', 'b2', LOOP),
        stored('tool_use', { name: 'TaskStop', id: 'toolu_stop', input: { task_id: 'b2' } }),
        stored('tool_result', {
          tool_use_id: 'toolu_stop',
          is_error: true,
          content: 'No task found with ID: b2',
        }),
        result(),
      ]).map((command) => command.taskId),
    ).toEqual(['b2']);
  });

  it('leaves out a command the agent read back as ended, and keeps one still running', () => {
    expect(
      leftInBackground([
        ...startedInBackground('toolu_tests', 'b1', 'npm test'),
        ...startedInBackground('toolu_server', 'b4', 'npm run dev'),
        ...call(
          'TaskOutput',
          'toolu_read_tests',
          { task_id: 'b1', block: true, timeout: 30000 },
          { retrieval_status: 'success', task: { task_id: 'b1', status: 'completed' } },
        ),
        ...call(
          'TaskOutput',
          'toolu_read_server',
          { task_id: 'b4', block: false },
          { retrieval_status: 'not_ready', task: { task_id: 'b4', status: 'running' } },
        ),
        // An older CLI's read names the shell and reports its status at the top.
        ...call('BashOutput', 'toolu_old', { bash_id: 'b4' }, { shellId: 'b4', status: 'running' }),
        result(),
      ]).map((command) => command.taskId),
    ).toEqual(['b4']);
  });

  it('lists a command its timeout moved to the background, reading the path from the notice', () => {
    // 2.1.325 named the task but not the output file in its structured result.
    const taskId = 'bv1v0qi0u';
    const path = `${OUTPUT}/${taskId}.output`;
    expect(
      leftInBackground([
        bash('toolu_suite', 'pytest -q tests/', { timeout: 120000 }),
        stored('tool_result', {
          tool_use_id: 'toolu_suite',
          is_error: false,
          content:
            'Command did not complete within its 120s timeout and was moved to the background ' +
            `(ID: ${taskId}). Output is being written to: ${path}. You will be notified when it completes.`,
          structured_output: {
            stdout: '',
            stderr: '',
            interrupted: false,
            isImage: false,
            noOutputExpected: false,
            backgroundTaskId: taskId,
            timedOutAfterMs: 120000,
          },
        }),
        result(),
      ]),
    ).toEqual([{ taskId, command: 'pytest -q tests/', outputPath: path }]);
  });

  it('proves nothing from a launch that failed or from a subagent’s own call', () => {
    expect(
      leftInBackground([
        bash('toolu_bad', 'npm run dev', { run_in_background: true }),
        stored('tool_result', {
          tool_use_id: 'toolu_bad',
          is_error: true,
          content: 'Permission denied',
        }),
        stored('tool_use', {
          name: 'Bash',
          id: 'toolu_child',
          input: { command: LOOP, run_in_background: true },
          parent_tool_use_id: 'toolu_agent',
        }),
        stored('tool_result', {
          tool_use_id: 'toolu_child',
          is_error: false,
          content: 'Command running in background with ID: b9.',
          structured_output: { backgroundTaskId: 'b9' },
          parent_tool_use_id: 'toolu_agent',
        }),
        result(),
      ]),
    ).toEqual([]);
  });

  it('reads nothing into another runtime’s records or into shell text', () => {
    expect(
      leftInBackground([
        // Codex records a command and, when it ends, its result; one with no
        // result could be running or lost, and the record cannot say which.
        stored('tool_use', { name: 'commandExecution', id: 'item_1', input: 'npm run dev' }),
        // OpenCode, Kilo and pi run `bash`; a `&` in the command proves nothing.
        stored('tool_use', { name: 'bash', id: 'call_1', input: { command: 'npm run dev &' } }),
        stored('tool_result', { tool_use_id: 'call_1', is_error: false, content: '[1] 4242' }),
        // Claude's own Bash, asked for the background, whose result names no task.
        bash('toolu_old', LOOP, { run_in_background: true }),
        stored('tool_result', {
          tool_use_id: 'toolu_old',
          is_error: false,
          content: 'Command running in background with ID: b5.',
        }),
        result(),
      ]),
    ).toEqual([]);
  });
});

describe('subagents started in the background', () => {
  const at = (event: AgentJobEventApi, seconds: number): AgentJobEventApi => ({
    ...event,
    created_at: new Date(Date.UTC(2026, 11, 23, 9, 0, 0) + seconds * 1000).toISOString(),
  });
  const input = { description: 'Count', prompt: 'Count slowly.', run_in_background: true };
  const launch = () => at(stored('tool_use', { name: 'Agent', id: 'toolu_agent', input }), 0);
  const launched = () =>
    at(
      stored('tool_result', {
        tool_use_id: 'toolu_agent',
        is_error: false,
        content: 'Async agent launched successfully.',
        structured_output: { isAsync: true, status: 'async_launched', agentId: 'a0bc416394' },
      }),
      0.237,
    );
  const end = () => at(ended('a0bc416394', 'toolu_agent'), 76);

  it('marks the call that started one with its end and the time from start to end', () => {
    const fold = new TranscriptFold();
    fold.append([launch(), launched()]);
    expect(fold.rows[0]).toMatchObject({ durationMs: 237 });
    expect(fold.rows[0]).not.toHaveProperty('backgroundMs');
    fold.append([end()]);
    expect(fold.rows[0]).toMatchObject({
      tool: 'Agent',
      durationMs: 237,
      backgroundEnd: 'completed',
      backgroundMs: 76_000,
    });
  });

  it('marks it the same when its end was recorded before the launch’s result', () => {
    const [row] = displayEvents([launch(), end(), launched()]);
    expect(row).toMatchObject({ backgroundEnd: 'completed', backgroundMs: 76_000 });
  });
});
