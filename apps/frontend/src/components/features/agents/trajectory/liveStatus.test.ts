import { describe, expect, it } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import type { ToldSpan, TrajectoryRecord } from '@/lib/api/agents/spans';
import { attemptsOf, NO_TRAJECTORY, withRead, withRecords } from '@/lib/trajectory/trajectory';
import { RUNNING_JOB } from '@/test/agentJobs';
import { attemptLog, call, happened, text } from '@/test/trajectories';
import { toDisplayJob } from '../adapt/jobAdapter';
import { turnRows } from '../adapt/turnRows';
import { liveStatusOf, type LiveStatus } from './liveStatus';

// Turns told record by record, as the server's `EventReader` writes them. Times are in seconds.

type Told = Record<string, unknown>;

const at = (seconds: number) => new Date(Date.UTC(2026, 11, 29, 12) + seconds * 1000).toISOString();
const secondsOf = (time: string | undefined) =>
  time === undefined ? undefined : (Date.parse(time) - Date.UTC(2026, 11, 29, 12)) / 1000;

const opens = (no: number, kind: ToldSpan['kind'], seconds: number, fields: Told = {}): Told => ({
  record: 'open',
  no,
  kind,
  at: at(seconds),
  ...fields,
});
const answers = (no: number, seconds: number, fields?: Told) =>
  opens(no, 'answer', seconds, fields);
const writes = (no: number, seconds: number, fields?: Told) => opens(no, 'text', seconds, fields);
const calls = (no: number, seconds: number, fields: Told = {}) =>
  opens(no, 'tool', seconds, { name: 'Bash', input: { command: 'make' }, ...fields });
const starts = (no: number, name: string, seconds: number, fields?: Told) =>
  opens(no, 'event', seconds, { name, ...fields });
const says = (no: number, name: string, seconds: number, fields?: Told) =>
  starts(no, name, seconds, { state: 'done', ...fields });
const grows = (no: number, piece: string, fields?: Told): Told => ({
  record: 'grow',
  no,
  text: piece,
  ...fields,
});
const ends = (no: number, seconds: number, fields?: Told): Told => ({
  record: 'end',
  no,
  at: at(seconds),
  ...fields,
});
const notes = (no: number, fields: Told): Told => ({ record: 'note', no, ...fields });

const running = (runtime: AgentJobApi['runtime']) => ({ ...RUNNING_JOB, runtime });

/** The live status after each step, a list of records that one report of the host brings. */
function watch(runtime: AgentJobApi['runtime'], steps: Told[][]): LiveStatus[] {
  let held = withRead(NO_TRAJECTORY, [attemptLog([], { status: 'running' })]);
  let seq = 0;
  return steps.map((records) => {
    const placed = records.map((record) => ({ attempt_id: 1, seq: (seq += 1), ...record }));
    held = withRecords(held, RUNNING_JOB.id, placed as unknown as TrajectoryRecord[]);
    const attempts = attemptsOf(held, RUNNING_JOB.id);
    return liveStatusOf(attempts[0], running(runtime), turnRows(attempts, running(runtime)));
  });
}

const SHORT: Record<string, string> = {
  'Starting agent': 'starting',
  'Waiting for first response': 'first',
  'Running tool call': 'calling',
  'Waiting for LLM response': 'waiting',
  'Retrying the request': 'retrying',
  'Receiving LLM response': 'receiving',
  'Summarizing the conversation': 'summarizing',
};

/** A turn of `runtime`: each step's records, with what the page says after them and since when. */
function expectTurn(runtime: AgentJobApi['runtime'], steps: [string, ...Told[]][]) {
  const seen = watch(
    runtime,
    steps.map(([, ...records]) => records),
  ).map(({ stage, note, startedAt }) =>
    note === undefined ? stage : `${SHORT[note]} ${secondsOf(startedAt) ?? '?'}`,
  );
  expect(seen).toEqual(steps.map(([said]) => said));
}

describe('what a turn’s agent does, from record to record', () => {
  it('follows Claude Code from its setup to its end', () => {
    expectTurn('claude-code', [
      ['setup', says(1, 'started', 1, { data: { resident_state: 'stopped' } })],
      ['setup', starts(2, 'workspace_preparing', 2)],
      ['setup', says(3, 'checked_out', 3)],
      // Its CLI says that it has started, which the prompt's handover does not.
      ['starting 4', ends(2, 4)],
      ['starting 4', says(4, 'turn_started', 5)],
      ['first 6', says(5, 'init', 6)],
      ['retrying 6', says(6, 'api_retry', 7, { data: { attempt: 1 } })],
      ['waiting 8', answers(7, 8), opens(8, 'thinking', 8, { state: 'done', output: 'Plan' })],
      ['receiving 9', writes(9, 9), grows(9, 'He')],
      ['receiving 9', grows(9, 'llo')],
      ['waiting 11', ends(9, 11, { output: 'Hello' })],
      ['calling 12', calls(10, 12)],
      ['calling 12', ends(7, 12, { facts: { output_tokens: 5 } })],
      ['waiting 14', ends(10, 14, { state: 'failed', output: 'Exit code 1' })],
      ['waiting 14', answers(11, 15), opens(12, 'thinking', 15, { state: 'done', output: 'Hm' })],
      ['receiving 16', writes(13, 16), grows(13, 'Done.')],
      ['waiting 17', ends(13, 17)],
      ['settled', ends(11, 18), says(14, 'result', 18)],
      // What the runtime tells after its end does not start the work again.
      ['settled', writes(15, 19), grows(15, 'Late')],
    ]);
  });

  it('follows Codex, and keeps the end of what its command prints', () => {
    const steps: [string, ...Told[]][] = [
      ['starting 2', says(1, 'started', 1), says(2, 'workspace_ready', 2)],
      // Its handshake comes before the prompt's handover.
      ['first 3', says(3, 'turn_started', 3)],
      ['first 3', starts(4, 'runtime_log', 4), grows(4, '{"method": "turn/started"}\n')],
      ['waiting 5', answers(5, 5), opens(6, 'thinking', 5, { facts: { summary: true } })],
      ['waiting 5', grows(6, 'Plan'), ends(6, 6)],
      ['receiving 7', writes(7, 7), grows(7, 'Hel')],
      ['waiting 8', grows(7, 'lo'), ends(7, 8)],
      ['calling 9', calls(8, 9, { name: 'commandExecution', input: 'make' })],
      ['calling 9', grows(8, 'step 1\n')],
      ['calling 9', grows(8, 'step 2\n')],
      ['calling 9', grows(8, 'x'.repeat(5000))],
      ['waiting 13', ends(8, 13, { output: 'all of it' })],
      ['settled', ends(5, 9), says(9, 'result', 14)],
    ];
    expectTurn('codex', steps);
    const tools = watch(
      'codex',
      steps.map(([, ...records]) => records),
    ).map(({ tool }) => tool);
    expect(tools[7]).toEqual({
      call: expect.objectContaining({ tool: 'Shell', detail: 'make', at: at(9) }),
    });
    expect(tools[8]?.output).toBe('step 1\n');
    expect(tools[9]?.output).toBe('step 1\nstep 2\n');
    expect(tools[10]?.output).toBe('x'.repeat(2000));
    expect(tools[11]).toBeUndefined();
  });

  it('follows OpenCode, which ends its texts long after the calls that follow them', () => {
    expectTurn('opencode', [
      ['starting 1', says(1, 'workspace_ready', 1)],
      ['first 2', says(2, 'turn_started', 2)],
      ['receiving 3', answers(3, 3), writes(4, 3), grows(4, 'Let')],
      ['receiving 3', grows(4, ' me check.')],
      ['calling 5', calls(5, 5, { name: 'bash' })],
      ['calling 5', grows(5, 'step 1\n', { reset: true })],
      ['calling 5', grows(5, 'step 1\nstep 2\n', { reset: true })],
      ['waiting 8', ends(5, 8, { output: 'done' })],
      ['receiving 9', writes(6, 9), grows(6, 'All')],
      ['receiving 9', grows(6, ' done')],
      ['receiving 9', ends(4, 11, { output: 'Let me check.' })],
      ['waiting 12', ends(6, 12, { output: 'All done' })],
      ['settled', ends(3, 12), says(7, 'result', 13)],
    ]);
  });

  it('says nothing while the turn waits for a sign-in, and times the start from it', () => {
    expectTurn('claude-code', [
      ['setup', says(1, 'started', 1), starts(2, 'workspace_preparing', 2)],
      ['starting 3', ends(2, 3)],
      ['agent', starts(3, 'subscription_sign_in_waiting', 4)],
      ['starting 60', ends(3, 60, { data: { phase: 'subscription_signed_in' } })],
      ['starting 60', says(4, 'turn_started', 61)],
      ['first 62', says(5, 'init', 62)],
    ]);
  });

  it('does not say that a process which still runs from an earlier turn is starting', () => {
    expectTurn('claude-code', [
      ['setup', says(1, 'started', 1, { data: { resident_state: 'live' } })],
      ['first 2', says(2, 'workspace_ready', 2)],
      ['first 2', says(3, 'turn_started', 3)],
      ['first 2', says(4, 'init', 4)],
    ]);
  });

  it.each(['done', 'stopped'])(
    'says that the conversation is summarized until that is %s',
    (state) => {
      expectTurn('claude-code', [
        ['calling 1', answers(1, 1), calls(2, 1)],
        ['waiting 2', ends(2, 2)],
        ['summarizing 3', ends(1, 1), starts(3, 'compaction_start', 3)],
        ['summarizing 3', starts(4, 'runtime_log', 4), grows(4, 'the next piece')],
        ['waiting 9', ends(3, 9, { state })],
        ['receiving 10', answers(5, 10), writes(6, 10), grows(6, 'Go on')],
      ]);
      // Before the first answer, the wait for it begins again.
      expectTurn('codex', [
        ['first 1', says(1, 'turn_started', 1)],
        ['summarizing 2', starts(2, 'compaction_start', 2)],
        ['first 9', ends(2, 9, { state })],
        ['waiting 10', answers(3, 10), writes(4, 10, { state: 'done', output: 'Go on' })],
      ]);
    },
  );

  it('waits again when a request is retried after part of an answer', () => {
    const retry = (no: number, seconds: number) => says(no, 'api_retry', seconds);
    expectTurn('claude-code', [
      ['receiving 1', answers(1, 1), writes(2, 1), grows(2, 'Partial')],
      ['retrying 2', ends(2, 2, { state: 'failed' }), ends(1, 2, { state: 'failed' }), retry(3, 2)],
      ['retrying 2', retry(4, 3)],
      ['receiving 4', answers(5, 4), writes(6, 4), grows(6, 'Resumed')],
    ]);
    // OpenCode's text stays open, and only its answer says when it was cut.
    const cut = notes(2, { at: at(2), facts: { status: 'failed' } });
    expectTurn('opencode', [
      ['receiving 1', answers(1, 1), writes(2, 1, { parent: 1 }), grows(2, 'Partial')],
      ['retrying 2', cut, ends(1, 2, { state: 'failed' }), retry(3, 2)],
      ['retrying 2', retry(4, 3)],
      ['receiving 4', answers(5, 4), writes(6, 4), grows(6, 'Resumed')],
      ['receiving 4', ends(2, 2, { state: 'failed', output: 'Partial' })],
      ['waiting 6', ends(6, 6)],
    ]);
    // The answer before the request was whole, though its text is not told whole yet.
    expectTurn('opencode', [
      ['receiving 1', answers(1, 1), writes(2, 1, { parent: 1 }), grows(2, 'First answer')],
      ['receiving 1', ends(1, 2, { facts: { output_tokens: 5 } })],
      ['retrying 2', retry(3, 3)],
      ['receiving 4', answers(4, 4), writes(5, 4, { parent: 4 }), grows(5, 'Second')],
      ['receiving 4', ends(2, 2, { output: 'First answer' })],
    ]);
  });

  it('says that a request is retried until the model answers it, in words or not', () => {
    const retry = (no: number, seconds: number, fields: Parameters<typeof says>[3] = {}) =>
      says(no, 'api_retry', seconds, fields);
    expectTurn('claude-code', [
      ['calling 1', answers(1, 1), calls(2, 1)],
      ['waiting 3', ends(2, 3)],
      ['retrying 3', retry(3, 4)],
      ['waiting 3', answers(4, 9), opens(5, 'thinking', 9, { state: 'done' })],
      // The refusal is a subagent's: the agent itself is not kept waiting.
      ['waiting 3', retry(6, 10, { agent: 2 })],
      ['calling 11', calls(7, 11)],
      ['calling 11', retry(8, 12)],
    ]);
    // The request that writes a compaction's summary.
    expectTurn('claude-code', [
      ['receiving 1', answers(1, 1), writes(2, 1), grows(2, 'Hello')],
      ['waiting 2', ends(2, 2), ends(1, 2)],
      ['summarizing 3', starts(3, 'compaction_start', 3)],
      ['retrying 3', retry(4, 4)],
      ['waiting 8', ends(3, 8)],
    ]);
  });

  it('says nothing after an error, until the agent goes on', () => {
    const error = (no: number, seconds: number) =>
      says(no, 'error', seconds, { state: 'failed', output: 'overloaded' });
    expectTurn('claude-code', [
      ['calling 1', answers(1, 1), calls(2, 1)],
      ['agent', ends(1, 1), error(3, 2)],
      ['agent', answers(4, 3, { state: 'done', facts: { output_tokens: 0 } })],
      ['waiting 4', answers(5, 4), writes(6, 4, { state: 'done', output: 'Go on' })],
      ['calling 5', calls(7, 5)],
      ['waiting 6', ends(7, 6)],
      ['agent', error(8, 7)],
      ['retrying 8', says(9, 'api_retry', 8)],
    ]);
    expectTurn('claude-code', [
      ['first 1', says(1, 'turn_started', 1)],
      ['agent', error(2, 2)],
      ['first 3', says(3, 'init', 3)],
    ]);
  });

  it.each(['cancelled_by_owner', 'shared_workspace_settled', 'attempt_superseded'])(
    'is over at %s, whatever still comes',
    (name) => {
      expectTurn('claude-code', [
        ['calling 1', answers(1, 1), calls(2, 1)],
        ['settled', says(3, name, 2)],
        ['settled', ends(2, 3, { state: 'stopped', output: 'Stopped' })],
        ['settled', says(4, 'turn_started', 4)],
      ]);
    },
  );

  it('goes on past a result that did not end the turn', () => {
    expectTurn('claude-code', [
      ['calling 1', answers(1, 1), calls(2, 1, { name: 'Agent', input: { prompt: 'Count' } })],
      [
        'waiting 2',
        grows(2, 'Launched.'),
        notes(2, {
          facts: { task_id: 'a0', returned_ms: 1000 },
        }),
      ],
      ['waiting 2', ends(1, 3), says(3, 'result', 3, { data: { settles_turn: false } })],
      ['calling 5', answers(4, 5, { agent: 2 }), calls(5, 5, { parent: 4, agent: 2 })],
      // The subagent's own turn ended.
      ['calling 5', says(6, 'result', 6, { agent: 2 })],
      ['waiting 7', ends(5, 7)],
      ['waiting 7', ends(2, 8, { facts: { status: 'completed' } }), ends(4, 7)],
      ['settled', says(7, 'result', 9)],
    ]);
  });
});

describe('the calls that run', () => {
  const bash = { name: 'Bash', input: { command: 'npm test' } };
  const read = { name: 'Read', input: { file_path: 'a.ts' } };

  it('are one stretch until the last returns, named by the newest still running', () => {
    const steps: [string, ...Told[]][] = [
      ['calling 1', answers(1, 1), calls(2, 1, bash)],
      ['calling 1', calls(3, 2, read)],
      ['calling 1', ends(3, 3, { output: 'body' })],
      ['calling 1', calls(4, 4, read)],
      ['calling 1', ends(2, 5, { output: 'ok' })],
      ['waiting 6', ends(4, 6, { output: 'body' })],
      ['calling 8', calls(5, 8, bash)],
    ];
    expectTurn('claude-code', steps);
    const named = watch(
      'claude-code',
      steps.map(([, ...records]) => records),
    ).map(({ tool }) => tool?.call.spanId);
    expect(named).toEqual(['1:2', '1:3', '1:2', '1:4', '1:4', undefined, '1:5']);
  });

  it('come before a text that is written beside them', () => {
    expectTurn('claude-code', [
      ['calling 1', answers(1, 1), calls(2, 1)],
      ['calling 1', writes(3, 2), grows(3, 'Progress')],
      ['receiving 2', ends(2, 3)],
      ['waiting 4', ends(3, 4)],
    ]);
  });

  it('are over once they returned, though their work goes on', () => {
    expectTurn('claude-code', [
      ['calling 1', answers(1, 1), calls(2, 1)],
      ['waiting 3', notes(2, { facts: { task_id: 'b7', returned_ms: 2000 } })],
      ['receiving 4', writes(3, 4), grows(3, 'It runs.')],
      ['waiting 5', ends(3, 5)],
      ['waiting 5', ends(2, 60, { facts: { status: 'completed' } })],
    ]);
    // The clock was set back: when it returned is not known, but it did.
    expectTurn('claude-code', [
      ['calling 5', answers(1, 5), calls(2, 5)],
      ['waiting 5', notes(2, { facts: { task_id: 'b7' } })],
    ]);
  });

  const toolOf = (spans: Parameters<typeof attemptLog>[0], runtime = 'opencode' as const) => {
    const attempt = attemptLog(spans, { status: 'running' });
    return liveStatusOf(attempt, running(runtime), turnRows([attempt], RUNNING_JOB)).tool;
  };

  it('show what they printed only where it is known, and is a command’s', () => {
    const open = { state: 'open' as const };
    expect(toolOf([call('bash', { command: 'make' }, 'step 1\n', open)])?.output).toBe('step 1\n');
    expect(toolOf([call('bash', { command: 'make' }, '', open)])).toEqual({
      call: expect.objectContaining({ tool: 'bash' }),
    });
    // The records hold the beginning of it, so the newest is not known.
    const cut = call('bash', {}, 'step 1\n', { ...open, facts: { output_truncated: true } });
    expect(toolOf([cut])).toEqual({ call: expect.anything(), outputCut: true });
    expect(toolOf([call('edit', { path: 'a.ts' }, 'a diff', open)])?.output).toBeUndefined();
  });

  it('are the same object until something is said of them', () => {
    const attempt = attemptLog([call('bash', 'make', 'step 1\n', { state: 'open' })], {
      status: 'running',
    });
    const toolIn = (log: typeof attempt) =>
      liveStatusOf(log, RUNNING_JOB, turnRows([log], RUNNING_JOB)).tool;
    const more = attemptLog([text('Beside it')], { status: 'running' }).spans[0];
    const tool = toolIn(attempt);
    expect(tool).toBeDefined();
    expect(toolIn({ ...attempt, spans: [...attempt.spans, { ...more, no: 2 }] })).toBe(tool);
  });
});

describe('texts written side by side', () => {
  it('do not end each other: a subagent in the background works on beside the main text', () => {
    expectTurn('claude-code', [
      ['receiving 1', answers(1, 1), writes(2, 1), grows(2, 'One')],
      ['receiving 1', answers(3, 2, { agent: 9 }), opens(4, 'thinking', 2, { agent: 9 })],
      ['receiving 1', grows(2, ' piece')],
      ['calling 3', calls(5, 3, { agent: 9 })],
      ['receiving 1', ends(5, 4)],
      ['waiting 5', ends(2, 5)],
    ]);
  });
});

describe('when something began', () => {
  it('is not made up where the time is not known', () => {
    const status = (...spans: NonNullable<Parameters<typeof attemptLog>[0]>[number][]) => {
      const attempt = attemptLog([happened('turn_started'), ...spans], { status: 'running' });
      return liveStatusOf(attempt, running('codex'), []);
    };
    expect(status()).toEqual({ stage: 'agent', note: 'Waiting for first response' });
    expect(status(text('Hi'))).toEqual({ stage: 'agent', note: 'Waiting for LLM response' });
    const open = (started_at: string | null) =>
      call('Bash', 'make', null, { state: 'open', started_at });
    expect(status(open(null), open(at(3)))).toEqual({
      stage: 'agent',
      note: 'Running tool call',
      startedAt: at(3),
    });
  });
});

describe('the live status of a conversation', () => {
  const shown = (job: Partial<AgentJobApi>, status = 'running') =>
    toDisplayJob(
      { ...RUNNING_JOB, current_attempt_id: 2, ...job },
      {
        trajectory: withRead(NO_TRAJECTORY, [
          attemptLog([call('Bash', 'old', null, { state: 'open' })], { status: 'superseded' }),
          attemptLog([happened('turn_started', {}, { started_at: at(1) })], {
            attempt_id: 2,
            attempt_no: 2,
            status,
          }),
        ]),
      },
    );

  it('is that of its current attempt', () => {
    expect(shown({ runtime: 'pi' })).toMatchObject({
      liveStage: 'agent',
      liveNote: 'Waiting for first response',
      liveNoteStartedAt: at(1),
    });
  });

  it('is settled once the attempt is over, before the turn’s own row says so', () => {
    const job = shown({}, 'finished');
    expect(job.liveStage).toBe('settled');
    expect(job.liveNote).toBeUndefined();
  });

  it('is none where nothing runs', () => {
    for (const job of [shown({ state: 'succeeded' }), shown({ current_attempt_id: null })]) {
      expect([job.liveStage, job.liveNote, job.liveTool]).toEqual([
        undefined,
        undefined,
        undefined,
      ]);
    }
  });
});
