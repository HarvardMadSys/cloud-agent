import { describe, expect, it } from 'vitest';

import type { ToldSpan } from '@/lib/api/agents/spans';
import { RUNNING_JOB } from '@/test/agentJobs';
import { attemptLog, call, happened } from '@/test/trajectories';
import type { ToolUseEvent } from '../types';
import { turnRows, type TurnState } from './turnRows';

const ENDED: TurnState = { ...RUNNING_JOB, state: 'succeeded' };
const RUNNING: TurnState = RUNNING_JOB;

type Said = Partial<ToldSpan>;

function callsOf(
  spans: Parameters<typeof attemptLog>[0],
  turn: TurnState = ENDED,
  status = turn.state === 'running' ? 'running' : 'finished',
): ToolUseEvent[] {
  return turnRows([attemptLog(spans, { status })], turn).filter((row) => row.kind === 'tool_use');
}

/** The row of a call of `Bash`, after the turn unless `turn` says otherwise. */
function rowOf(fields: Said = {}, turn?: TurnState): ToolUseEvent {
  return callsOf([call('Bash', { command: 'npm test' }, null, fields)], turn)[0];
}

describe('what a call is shown as', () => {
  it('has all that is known of it', () => {
    const row = callsOf([
      call('search', { command: ['ls', '-la'] }, 'a\nb', {
        started_at: '2026-12-29T12:00:00+00:00',
        duration_ms: 1500,
        state: 'failed',
        facts: { call_id: 'call-1', server: 'docs', exit_code: 2, output_truncated: true },
        data: { kind: 'execute', structured_output: { lines: 2 }, is_error: true },
      }),
    ])[0];

    expect(row).toEqual({
      kind: 'tool_use',
      spanId: '1:1',
      attemptNo: 1,
      tool: 'search',
      mcpServer: 'docs',
      nativeKind: 'execute',
      input: { command: ['ls', '-la'] },
      detail: 'ls -la',
      at: '2026-12-29T12:00:00+00:00',
      durationMs: 1500,
      resultState: 'failed',
      output: ['a', 'b'],
      outputIsError: true,
      outputTruncated: true,
      structuredOutput: { lines: 2 },
      exitCode: 2,
    });
  });

  it('is shown without what nothing is known of', () => {
    expect(callsOf([{ kind: 'tool' }])[0]).toEqual({
      kind: 'tool_use',
      spanId: '1:1',
      attemptNo: 1,
      tool: 'Bash',
      detail: 'Running tool',
      at: null,
      resultState: 'received',
    });
  });

  it("names Codex's command Shell and keeps every other name as recorded", () => {
    const names = ['commandExecution', 'WebFetch', 'constructor'];
    expect(callsOf(names.map((name) => call(name, 'ls', null))).map(({ tool }) => tool)).toEqual([
      'Shell',
      'WebFetch',
      'constructor',
    ]);
  });

  it.each([
    ['git status', 'git status'],
    [{ command: 'npm test' }, 'npm test'],
    [{ cmd: 'make check' }, 'make check'],
    [{ command: ['git', 'diff'] }, 'git diff'],
    [{ command: ['git', 2] }, '{\n  "command": [\n    "git",\n    2\n  ]\n}'],
    [{ path: 'a.ts' }, '{\n  "path": "a.ts"\n}'],
    [42, '42'],
    ['', 'Running tool'],
    [null, 'Running tool'],
  ])('describes the input %j as %j', (input, detail) => {
    expect(callsOf([call('Bash', input, null)])[0].detail).toBe(detail);
  });

  it.each([
    ['out\nmore', ['out', 'more']],
    [{ lines: 2 }, ['{', '  "lines": 2', '}']],
    ['', undefined],
    [null, undefined],
  ])('gives the output %j by line, and none for a call that returned no words', (output, lines) => {
    const row = rowOf({ output });
    expect(row.output).toEqual(lines);
    expect(row.resultState).toBe('received');
  });

  it('keeps an exit code that is no failure to the runtime', () => {
    const row = rowOf({ facts: { exit_code: 1 }, output: 'no match' });
    expect(row).toMatchObject({ resultState: 'received', exitCode: 1 });
    expect(row.outputIsError).toBeUndefined();
  });
});

describe('how a call came out', () => {
  it('waits while the attempt runs, and has no result once it is over', () => {
    const open = { state: 'open' as const, output: 'half a line' };
    // What it printed so far is the live status's to show.
    const came = [rowOf(open, RUNNING), rowOf(open)];
    expect(came.map(({ resultState }) => resultState)).toEqual(['waiting', 'not_recorded']);
    expect(came.map(({ output }) => output)).toEqual([undefined, undefined]);
    // The attempt was replaced while the turn runs on.
    const [row] = callsOf([call('Bash', {}, null, open)], RUNNING, 'superseded');
    expect(row.resultState).toBe('not_recorded');
    expect(row.stoppedByOwner).toBeUndefined();
  });

  it.each([
    [{ state: 'done' }, 'received', undefined],
    [{ state: 'failed' }, 'failed', true],
    [{ state: 'stopped' }, 'cancelled', undefined],
    [{ state: 'done', facts: { status: 'skipped' } }, 'skipped', undefined],
  ] as const)('reads %j as %s', (fields, resultState, outputIsError) => {
    expect(rowOf(fields)).toMatchObject({ resultState, outputIsError });
  });

  it('shows a result of no known call by itself', () => {
    const spans = [
      happened('tool_result', { tool_use_id: 'gone' }, { output: 'orphan', state: 'failed' }),
      happened('tool_result', {}, { output: [{ type: 'text' }] }),
    ];
    expect(turnRows([attemptLog(spans)], ENDED)).toEqual([
      { kind: 'tool_result', text: 'orphan', resultState: 'failed', spanId: '1:1', attemptNo: 1 },
      {
        kind: 'tool_result',
        text: '[\n  {\n    "type": "text"\n  }\n]',
        resultState: 'received',
        spanId: '1:2',
        attemptNo: 1,
      },
    ]);
  });
});

describe('a call the owner stopped', () => {
  const NOTICE = "The user doesn't want to proceed with this tool use.";
  const STOPPED: TurnState = {
    ...RUNNING_JOB,
    state: 'cancelled',
    cancel_requested: true,
    current_attempt_id: 2,
  };
  const cancelled = call('Bash', { command: 'npm test' }, NOTICE, {
    state: 'stopped',
    facts: { status: 'cancelled' },
    data: { is_error: true, native_tool_status: 'cancelled' },
  });
  const summary = (rows: ToolUseEvent[]) =>
    rows.map((row) => [row.resultState, row.stoppedByOwner === true]);
  const attempts = (state: Partial<TurnState> = {}) => {
    const logs = [1, 2].map((attempt_id) =>
      attemptLog([cancelled], { attempt_id, attempt_no: attempt_id }),
    );
    return turnRows(logs, { ...STOPPED, ...state }).filter((row) => row.kind === 'tool_use');
  };

  it('is one that the Stop cancelled or left without a result, and no other', () => {
    const spans = [
      call('Bash', {}, 'Exit code 1', { state: 'failed' }),
      call('Read', {}, 'file body'),
      cancelled,
      call('Bash', {}, null, { state: 'open' }),
      happened('cancelled_by_owner'),
    ];
    const rows = turnRows([attemptLog(spans, { attempt_id: 2 })], STOPPED);
    expect(summary(rows.filter((row) => row.kind === 'tool_use'))).toEqual([
      ['failed', false],
      ['received', false],
      ['cancelled', true],
      ['not_recorded', true],
    ]);
    // The notice stays the call's result: the views decide where it shows.
    expect(rows[2]).toMatchObject({ output: [NOTICE], outputIsError: true });
  });

  it('is none of an earlier attempt, and none where nobody pressed Stop', () => {
    expect(summary(attempts())).toEqual([
      ['cancelled', false],
      ['cancelled', true],
    ]);
    // The turn ran out of time.
    expect(summary(attempts({ state: 'failed', cancel_requested: false }))).toEqual([
      ['cancelled', false],
      ['cancelled', false],
    ]);
  });

  it('waits while the stopping turn still runs, until it is cancelled', () => {
    const stopping: TurnState = { ...STOPPED, state: 'running', current_attempt_id: 1 };
    expect(summary([rowOf({ state: 'open' }, stopping)])).toEqual([['waiting', false]]);
    expect(summary(callsOf([cancelled], stopping))).toEqual([['cancelled', true]]);
  });
});

describe('work that goes on after its call returned', () => {
  // As `EventReader` tells a background command and a background subagent of Claude Code.
  const command = { stdout: '', backgroundTaskId: 'b7' };
  const agent = { isAsync: true, status: 'async_launched', agentId: 'a0' };

  it.each([
    ['a command', command],
    ['a subagent', agent],
  ])('says that the call returned while %s runs', (_what, structured_output) => {
    const running: Said = {
      state: 'open',
      output: 'It runs in the background.',
      facts: { returned_ms: 237 },
      data: { structured_output },
    };
    for (const turn of [RUNNING, ENDED]) {
      expect(rowOf(running, turn)).toMatchObject({
        resultState: 'received',
        output: ['It runs in the background.'],
        durationMs: 237,
        backgroundEnd: undefined,
        backgroundMs: undefined,
      });
    }
  });

  it.each([
    ['completed', 'done'],
    ['failed', 'failed'],
    ['stopped', 'stopped'],
    ['killed', 'stopped'],
  ] as const)('says that it ended %s, which is not how the call came out', (status, state) => {
    const row = rowOf({
      state,
      duration_ms: 76_000,
      output: 'It runs in the background.',
      facts: { returned_ms: 237, status },
      data: { structured_output: command, status, task_id: 'b7' },
    });
    expect(row).toMatchObject({
      resultState: 'received',
      outputIsError: undefined,
      durationMs: 237,
      backgroundEnd: status,
      backgroundMs: 76_000,
    });
  });

  it('knows an end that came before the call returned', () => {
    const early: Said = { state: 'open', facts: { status: 'failed' }, data: { status: 'failed' } };
    expect(rowOf(early, RUNNING).resultState).toBe('waiting');
    const row = rowOf({
      ...early,
      state: 'failed',
      duration_ms: 2000,
      data: { structured_output: command },
    });
    expect(row).toMatchObject({ resultState: 'received', backgroundEnd: 'failed' });
  });

  it('takes a call that returned at no known time for returned', () => {
    // The clock of the host was set back, so nothing says after how long.
    const untimed: Said = { state: 'open', data: { structured_output: command } };
    expect(rowOf(untimed, RUNNING)).toMatchObject({ resultState: 'received' });
    expect(rowOf({ ...untimed, facts: { status: 'completed' } })).toMatchObject({
      resultState: 'received',
      backgroundEnd: 'completed',
    });
  });
});
