import { describe, expect, it } from 'vitest';

import { attemptLog, call, happened, text } from '@/test/trajectories';

import { backgroundCommandsWithoutEnd } from './backgroundCommands';
import { turnRows } from './turnRows';

// Calls as the log tells Claude Code 2.1.337's.

type Call = ReturnType<typeof call>;

const LOOP = 'for i in $(seq 1 20); do echo "tick $i"; sleep 30; done';
const OUTPUT = '/tmp/claude-11001/-workspace/7c1d2e9a-0f4b-4c55-9a51-3be0c7d2a611/tasks';

/** `Bash` with `run_in_background`, answered as 2.1.334 and later answer it. */
function background(taskId: string, command: string, fields: Partial<Call> = {}): Call {
  const path = `${OUTPUT}/${taskId}.output`;
  return call(
    'Bash',
    { command, description: 'Run it in the background', run_in_background: true },
    `Command running in background with ID: ${taskId}. Output is being written to: ${path} ` +
      'You will be notified when it completes — do not poll that file or sleep while waiting.',
    {
      state: 'open',
      ...fields,
      facts: { returned_ms: 200, ...fields.facts },
      data: {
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
    },
  );
}

const ended = (taskId: string, command: string, status = 'completed') =>
  background(taskId, command, { state: 'done', duration_ms: 9000, facts: { status } });

const answered = (name: string, input: Record<string, unknown>, result: unknown) =>
  call(name, input, JSON.stringify(result), { data: { structured_output: result } });

/** The commands left by a turn with a list of spans for each attempt. */
function left(...attempts: Parameters<typeof attemptLog>[0][]) {
  const logs = attempts.map((spans, at) =>
    attemptLog([...(spans ?? []), happened('result')], { attempt_id: at + 1, attempt_no: at + 1 }),
  );
  return backgroundCommandsWithoutEnd(turnRows(logs));
}
const leftIds = (...attempts: Parameters<typeof left>) =>
  left(...attempts).map(({ taskId }) => taskId);

describe('commands a turn left in the background', () => {
  it('lists a loop the agent started in the background and then ended its turn on', () => {
    expect(
      left([
        background('bq7m2x4k1', LOOP),
        text("The loop is running in the background. I'll say “done” when it finishes."),
      ]),
    ).toEqual([{ taskId: 'bq7m2x4k1', command: LOOP, outputPath: `${OUTPUT}/bq7m2x4k1.output` }]);
  });

  it('leaves out a command whose end was recorded, however it ended', () => {
    expect(
      leftIds([
        ended('b1', 'npm test'),
        background('b2', LOOP),
        ended('b3', 'npm run dev', 'killed'),
      ]),
    ).toEqual(['b2']);
  });

  it('leaves out a command the agent stopped with TaskStop, in the same attempt only', () => {
    const stop = answered(
      'TaskStop',
      { task_id: 'b2' },
      { message: `Successfully stopped task: b2 (${LOOP})`, task_id: 'b2' },
    );
    expect(leftIds([background('b2', LOOP), stop])).toEqual([]);
    // A task id is unique only within one attempt.
    expect(leftIds([background('b2', LOOP)], [stop])).toEqual(['b2']);
  });

  it('keeps a command whose stop failed', () => {
    const stop = call('TaskStop', { task_id: 'b2' }, 'No task found with ID: b2', {
      state: 'failed',
    });
    expect(leftIds([background('b2', LOOP), stop])).toEqual(['b2']);
  });

  it('leaves out a command the agent read back as ended, and keeps one still running', () => {
    expect(
      leftIds([
        background('b1', 'npm test'),
        background('b4', 'npm run dev'),
        answered(
          'TaskOutput',
          { task_id: 'b1', block: true, timeout: 30000 },
          { retrieval_status: 'success', task: { task_id: 'b1', status: 'completed' } },
        ),
        answered(
          'TaskOutput',
          { task_id: 'b4', block: false },
          { retrieval_status: 'not_ready', task: { task_id: 'b4', status: 'running' } },
        ),
        // An older CLI's read names the shell and reports its status at the top.
        answered('BashOutput', { bash_id: 'b4' }, { shellId: 'b4', status: 'running' }),
      ]),
    ).toEqual(['b4']);
  });

  it('lists a command its timeout moved to the background, reading the path from the notice', () => {
    // 2.1.325 named the task but not the output file in its structured result.
    const taskId = 'bv1v0qi0u';
    const path = `${OUTPUT}/${taskId}.output`;
    const moved = call(
      'Bash',
      { command: 'pytest -q tests/', timeout: 120000 },
      'Command did not complete within its 120s timeout and was moved to the background ' +
        `(ID: ${taskId}). Output is being written to: ${path}. You will be notified when it completes.`,
      {
        state: 'open',
        facts: { returned_ms: 120_000 },
        data: { structured_output: { backgroundTaskId: taskId, timedOutAfterMs: 120000 } },
      },
    );
    expect(left([moved])).toEqual([{ taskId, command: 'pytest -q tests/', outputPath: path }]);
  });

  it('proves nothing from a launch that failed or from a subagent’s own call', () => {
    expect(
      leftIds([
        call('Bash', { command: 'npm run dev', run_in_background: true }, 'Permission denied', {
          state: 'failed',
        }),
        call('Agent', { prompt: 'Watch' }, null, { state: 'open' }),
        background('b9', LOOP, { agent: 2 }),
      ]),
    ).toEqual([]);
  });

  it('reads nothing into another runtime’s records or into shell text', () => {
    expect(
      leftIds([
        // Codex tells a command and, when it ends, its result; one with no result could be running
        // or lost, and the log cannot say which.
        call('commandExecution', 'npm run dev', null, { state: 'open' }),
        // OpenCode, Kilo and pi run `bash`; a `&` in the command proves nothing.
        call('bash', { command: 'npm run dev &' }, '[1] 4242'),
        // Claude's own Bash, asked for the background, whose result names no task.
        call(
          'Bash',
          { command: LOOP, run_in_background: true },
          'Command running in background with ID: b5.',
        ),
      ]),
    ).toEqual([]);
  });
});
