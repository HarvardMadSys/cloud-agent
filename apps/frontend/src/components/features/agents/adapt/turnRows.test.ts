import { describe, expect, it } from 'vitest';

import type { AttemptLog, ToldSpan } from '@/lib/api/agents/spans';
import { apply } from '@/lib/trajectory/apply';
import { RUNNING_JOB } from '@/test/agentJobs';
import {
  attemptLog,
  call,
  happened,
  ownerMessage,
  text,
  thinking,
  told,
} from '@/test/trajectories';
import type { AgentEvent } from '../types';
import { runsUnderGoal, subagentRows, turnRows, type TurnState } from './turnRows';

const RUNNING: TurnState = RUNNING_JOB;
const ENDED: TurnState = { ...RUNNING_JOB, state: 'succeeded' };
const STOPPED: TurnState = { ...RUNNING_JOB, state: 'cancelled', cancel_requested: true };
const open = { state: 'open' } as const;

type Spans = Parameters<typeof attemptLog>[0];

const live = (spans: Spans, fields: Partial<AttemptLog> = {}) =>
  attemptLog(spans, { status: 'running', ...fields });
const rowsOf = (spans: Spans, turn = ENDED) => turnRows([attemptLog(spans)], turn);

/** A row in a word: its kind, and what it says or calls. */
function said(row: AgentEvent): string {
  if (row.kind === 'tool_use') return `${row.tool} ${row.detail}`;
  return row.kind === 'model_retry' ? `retry ${row.attempt}` : `${row.kind}: ${row.text}`;
}

describe('what the agent and the owner wrote', () => {
  it('is a row for each text, each block of reasoning and each message of the owner', () => {
    expect(
      rowsOf([
        { kind: 'answer' },
        thinking('First block.', { parent: 1, facts: { summary: true } }),
        thinking('All of it.', { parent: 1 }),
        text('The result.', { parent: 1 }),
        ownerMessage('Also run lint'),
      ]),
    ).toEqual([
      { kind: 'thinking', text: 'First block.', summary: true, spanId: '1:2', attemptNo: 1 },
      { kind: 'thinking', text: 'All of it.', spanId: '1:3', attemptNo: 1 },
      { kind: 'message', text: 'The result.', spanId: '1:4', attemptNo: 1 },
      { kind: 'user_message', text: 'Also run lint', spanId: '1:5', attemptNo: 1 },
    ]);
  });

  it('leaves out the notices of the runtime that the model repeated', () => {
    expect(
      rowsOf([
        text('Done.\n<system-reminder> Agents report: a29e</system-reminder>'),
        text('<system-reminder>\nonly\n</system-reminder>'),
      ]).map(said),
    ).toEqual(['message: Done.']);
  });

  it('is no row until there are words', () => {
    expect(
      rowsOf([
        thinking(''),
        thinking('', open),
        { kind: 'thinking' },
        text(' ', open),
        { kind: 'text' },
      ]),
    ).toEqual([]);
  });

  it('streams while the model writes it, and not after', () => {
    const streams = (spans: Spans, turn = RUNNING, status = 'running') =>
      turnRows([attemptLog(spans, { status })], turn).map(
        (row) => row.kind === 'message' && row.streaming === true,
      );
    expect(streams([text('Let me ', open), text('Done.')])).toEqual([true, false]);
    // OpenCode says that a text was cut, and ends it only with the turn.
    expect(streams([text('Let me ', { ...open, facts: { status: 'failed' } })])).toEqual([false]);
    // Nor does it end one as the next answer begins.
    const first = text('First.', { parent: 1, ...open });
    const second = [told('answer', open), text('Second', { parent: 3, ...open })];
    expect(streams([told('answer'), first, ...second])).toEqual([false, true]);
    expect(streams([told('answer', open), first])).toEqual([true]);
    // A turn stopped while the model wrote has no more of the text than this.
    expect(streams([text('Half an answ', open)], STOPPED, 'finished')).toEqual([false]);
    expect(streams([text('Half an answ', open)], RUNNING, 'superseded')).toEqual([false]);
  });
});

describe('a goal', () => {
  const started = (producers: string[]) =>
    happened('started', { context_injections: producers.map((producer) => ({ producer })) });

  it('is known from what the platform added to the prompt', () => {
    expect(runsUnderGoal(attemptLog([started(['memory', 'goal'])]))).toBe(true);
    expect(runsUnderGoal(attemptLog([started(['memory'])]))).toBe(false);
    expect(runsUnderGoal(attemptLog([happened('started')]))).toBe(false);
    expect(runsUnderGoal(attemptLog([happened('init')]))).toBeUndefined();
  });

  it('marks the texts of the attempts that ran under it', () => {
    const attempts = [
      attemptLog([started([]), text('one')], { attempt_id: 1 }),
      attemptLog([started(['goal']), text('two')], { attempt_id: 2 }),
    ];
    const texts = turnRows(attempts, ENDED).filter((row) => row.kind === 'message');
    expect(texts.map((row) => row.underGoal)).toEqual([undefined, true]);
  });
});

describe('the milestones of an attempt', () => {
  const milestones = (spans: Spans) =>
    rowsOf(spans).map((row) => (row.kind === 'lifecycle' ? row.text : said(row)));

  it('name their span, their time, and when a host claimed the attempt', () => {
    const attempt = attemptLog(
      [
        happened('started', {}, { started_at: '2026-12-29T12:00:01+00:00' }),
        happened(
          'workspace_preparing',
          {},
          { started_at: '2026-12-29T12:00:02+00:00', duration_ms: 1500 },
        ),
        happened('error', {}, { output: 'Repository not found', state: 'failed' }),
      ],
      { attempt_id: 7, attempt_no: 2, started_at: '2026-12-29T12:00:00+00:00' },
    );
    const place = { attemptNo: 2, claimedAt: '2026-12-29T12:00:00+00:00' };
    expect(turnRows([attempt], ENDED)).toEqual([
      {
        ...place,
        kind: 'lifecycle',
        text: 'started',
        at: '2026-12-29T12:00:01+00:00',
        spanId: '7:1',
      },
      {
        ...place,
        kind: 'lifecycle',
        text: 'workspace_preparing',
        at: '2026-12-29T12:00:02+00:00',
        endedAt: '2026-12-29T12:00:03.500Z',
        spanId: '7:2',
      },
      { ...place, kind: 'lifecycle', text: 'Repository not found', spanId: '7:3' },
    ]);
  });

  it('have a new row once the attempt is claimed', () => {
    const attempt = live([happened('started')]);
    const [before] = turnRows([attempt], RUNNING);
    const [after] = turnRows([{ ...attempt, started_at: '2026-12-29T12:00:00Z' }], RUNNING);
    expect(before).toMatchObject({ claimedAt: null });
    expect(after).toMatchObject({ claimedAt: '2026-12-29T12:00:00Z' });
  });

  it('are said once when the platform and the CLI both say them', () => {
    expect(milestones([happened('init'), happened('init'), happened('checked_out')])).toEqual([
      'init',
      'checked_out',
    ]);
    // The platform starting a turn and the agent coming up are two things.
    expect(milestones([happened('started'), happened('init')])).toEqual(['started', 'init']);
    expect(milestones([happened('init'), text('Hi'), happened('init')])).toEqual([
      'init',
      'message: Hi',
      'init',
    ]);
  });

  it('are kept for each attempt, while its interruptions are said once', () => {
    const ready = happened('workspace_preparing', {}, { duration_ms: 1000 });
    const attempts = [1, 2].map((id) =>
      attemptLog([ready, happened('attempt_superseded')], { attempt_id: id, attempt_no: id }),
    );
    expect(turnRows(attempts, ENDED).map(({ spanId }) => spanId)).toEqual([
      '1:1',
      '1:2',
      '2:1',
      '2:2',
    ]);
    const quiet = [1, 2].map((id) =>
      attemptLog(id === 1 ? [ready] : [ready, happened('checked_out')], {
        attempt_id: id,
        attempt_no: id,
      }),
    );
    // The second attempt's workspace gets ready as well.
    expect(turnRows(quiet, ENDED).map(({ spanId }) => spanId)).toEqual(['1:1', '2:1', '2:2']);
    const interrupted = [1, 2].map((id) =>
      attemptLog([happened('attempt_superseded')], { attempt_id: id, attempt_no: id }),
    );
    expect(turnRows(interrupted, ENDED).map(({ spanId }) => spanId)).toEqual(['1:1']);
  });
});

describe('a model provider being retried', () => {
  const retry = (attempt: number) =>
    happened(
      'api_retry',
      { attempt, max_retries: 15, retry_delay_ms: 1000 * 2 ** attempt, error_status: 529 },
      { started_at: `2026-12-19T10:00:0${attempt}Z` },
    );

  it('is one row with the latest numbers and the first notice’s place', () => {
    const rows = rowsOf([
      happened('init'),
      ...[1, 2, 3, 4, 5, 6].map((attempt) => retry(attempt)),
      text('Done.'),
    ]);
    expect(rows.map(({ kind }) => kind)).toEqual(['lifecycle', 'model_retry', 'message']);
    expect(rows[1]).toEqual({
      kind: 'model_retry',
      attempt: 6,
      maxRetries: 15,
      delayMs: 64000,
      notices: 6,
      at: '2026-12-19T10:00:06Z',
      attemptNo: 1,
      spanId: '1:2',
    });
  });

  it('is a row for each request, and for each attempt of the turn', () => {
    const attempts = [
      attemptLog([retry(1), call('Bash', 'ls', ''), retry(1)]),
      attemptLog([retry(1)], { attempt_id: 2, attempt_no: 2 }),
    ];
    expect(turnRows(attempts, ENDED).map((row) => [row.kind, row.spanId])).toEqual([
      ['model_retry', '1:1'],
      ['tool_use', '1:2'],
      ['model_retry', '1:3'],
      ['model_retry', '2:1'],
    ]);
  });

  it('is the same row until another notice comes', () => {
    const notices = [1, 2, 3].map(retry);
    const attempt = live(notices);
    const [row] = turnRows([attempt], RUNNING);
    const { spans } = live([...notices, text('Go', open)]);
    expect(turnRows([{ ...attempt, spans: [...attempt.spans, spans[3]] }], RUNNING)[0]).toBe(row);
  });
});

describe('the end of a run the owner stopped', () => {
  const lines = (attempts: AttemptLog[], turn: TurnState) =>
    turnRows(attempts, turn).flatMap((row) => (row.kind === 'lifecycle' ? [row.text] : []));
  const abort = (output: string) => happened('error', {}, { output, state: 'failed' });

  it.each(['Aborted', 'Request was aborted', 'AbortError: The operation was cancelled'])(
    'is said once, whatever the runtime calls it: %s',
    (word) => {
      const [aborted, result, stop] = [
        abort(word),
        happened('result'),
        happened('cancelled_by_owner'),
      ];
      // OpenCode's own word comes before the platform's record, and pi's after it.
      for (const spans of [
        [aborted, result, stop],
        [stop, aborted, result],
      ]) {
        expect(lines([attemptLog(spans)], STOPPED)).toEqual(['cancelled_by_owner']);
      }
    },
  );

  it('changes no other error, and none of an earlier attempt', () => {
    const attempts = [
      attemptLog([abort('Aborted')], { attempt_id: 1 }),
      attemptLog([abort('The provider refused the request'), happened('cancelled_by_owner')], {
        attempt_id: 2,
      }),
    ];
    expect(lines(attempts, { ...STOPPED, current_attempt_id: 2 })).toEqual([
      'Aborted',
      'The provider refused the request',
      'cancelled_by_owner',
    ]);
  });

  it('is not told where nobody pressed Stop, or the turn finished before it', () => {
    const attempts = [attemptLog([abort('Aborted')])];
    // It ran out of time.
    expect(lines(attempts, { ...RUNNING_JOB, state: 'failed' })).toEqual(['Aborted']);
    expect(lines(attempts, { ...STOPPED, state: 'succeeded' })).toEqual(['Aborted']);
  });
});

describe('a subagent of Claude Code', () => {
  const attempt = attemptLog([
    call('Agent', { prompt: 'Review' }, 'Report'),
    thinking('Looking at the tests', { agent: 1 }),
    call('Read', { file_path: 'a.ts' }, 'file body', { agent: 1 }),
    call('Agent', { prompt: 'Go deeper' }, 'found', { agent: 1 }),
    text('Deep text', { agent: 4 }),
    call('Grep', 'x', 'none', { agent: 4 }),
    happened('result', {}, { agent: 1 }),
    happened('error', {}, { agent: 1, output: 'It failed', state: 'failed' }),
    text('Tests pass', { agent: 1 }),
    text('The main reply'),
  ]);

  it('leaves only its calls among the main rows, each with the call that started it', () => {
    expect(
      turnRows([attempt], ENDED).map((row) => [
        row.spanId,
        said(row).split(' ')[0],
        row.kind === 'tool_use' ? row.starter : undefined,
      ]),
    ).toEqual([
      ['1:1', 'Agent', undefined],
      ['1:3', 'Read', '1:1'],
      ['1:4', 'Agent', '1:1'],
      ['1:6', 'Grep', '1:4'],
      ['1:10', 'message:', undefined],
    ]);
  });

  it('is read as its own conversation, without what the agents it started did', () => {
    const rows = subagentRows(attempt, { call: 1, threads: [] }, ENDED);
    expect(rows.map(({ kind, spanId }) => [kind, spanId])).toEqual([
      ['thinking', '1:2'],
      ['tool_use', '1:3'],
      ['tool_use', '1:4'],
      ['message', '1:9'],
    ]);
    expect(rows[1]).toMatchObject({ tool: 'Read', output: ['file body'], starter: undefined });
    // Read again, nothing is drawn again.
    const again = subagentRows(attempt, { call: 1, threads: [] }, ENDED);
    expect(again.every((row, at) => row === rows[at])).toBe(true);
  });

  it('leaves out the notices of the runtime that it repeated', () => {
    const repeated = attemptLog([
      call('Agent', { prompt: 'Explore' }, 'Report'),
      text('40% done.\n<system-reminder> Progress [2/5]', { agent: 1 }),
    ]);
    expect(subagentRows(repeated, { call: 1, threads: [] }, ENDED).map(said)).toEqual([
      'message: 40% done.',
    ]);
  });
});

describe('a thread of Codex', () => {
  const texts = (rows: AgentEvent[]) => rows.map(said);
  const of = (agent_thread_id: string) => ({ data: { agent_thread_id } });

  // One call that started two threads, as `EventReader` tells it.
  const shared = attemptLog([
    { kind: 'answer', ...open },
    call(
      'spawn_agent',
      { tool: 'spawnAgent', prompt: 'A', receiverThreadIds: [] },
      { receiverThreadIds: ['t1', 't2'], agentsStates: {} },
      { parent: 1, facts: { call_id: 's1', status: 'completed' } },
    ),
    { kind: 'answer', parent: 2, agent: 2, ...open },
    text('One writes', { parent: 3, agent: 2, ...of('t1') }),
    text('Two writes', { parent: 3, agent: 2, ...of('t2') }),
    call('commandExecution', 'pwd', 'b', { parent: 3, agent: 2, ...of('t2') }),
  ]);

  // Two calls at once: a thread that spoke before either named it is an event of its own.
  const spawn = (id: string, thread: string, prompt: string) =>
    call(
      'spawn_agent',
      { tool: 'spawnAgent', prompt, receiverThreadIds: [] },
      { receiverThreadIds: [thread], agentsStates: { [thread]: { status: 'running' } } },
      { parent: 1, facts: { call_id: id, status: 'completed' } },
    );
  const atOnce = attemptLog([
    { kind: 'answer' },
    spawn('s1', 'ta', 'A'),
    spawn('s2', 'tb', 'B'),
    happened('agent', {}, { facts: { call_id: 'ta' } }),
    { kind: 'answer', parent: 4, agent: 4 },
    text('Early A whole', { parent: 5, agent: 4, ...of('ta') }),
    call('commandExecution', 'ls', 'a', { parent: 5, agent: 4, ...of('ta') }),
    { kind: 'answer', parent: 3, agent: 3 },
    call('commandExecution', 'pwd', 'b', { parent: 8, agent: 3, ...of('tb') }),
    text('A done', { parent: 5, agent: 4, ...of('ta') }),
    text('B writes', { parent: 8, agent: 3, ...of('tb') }),
    text('All done.', { parent: 1 }),
  ]);

  it('is apart from the others that the same call started', () => {
    const read = (threads: string[]) => texts(subagentRows(shared, { call: 2, threads }, ENDED));
    expect(read(['t1'])).toEqual(['message: One writes']);
    expect(read(['t2'])).toEqual(['message: Two writes', 'Shell pwd']);
    // Until the call returns, only the call is known.
    expect(read([])).toEqual(['message: One writes', 'message: Two writes', 'Shell pwd']);
  });

  it('is found by its name where its records name no call', () => {
    const read = (call: number, threads: string[]) =>
      texts(subagentRows(atOnce, { call, threads }, ENDED));
    expect(read(2, ['ta'])).toEqual(['message: Early A whole', 'Shell ls', 'message: A done']);
    expect(read(3, ['tb'])).toEqual(['Shell pwd', 'message: B writes']);
  });

  it('is named by its calls, since what started them can be no row', () => {
    const calls = turnRows([atOnce], ENDED).filter((row) => row.kind === 'tool_use');
    expect(calls.map(({ tool, starter, thread }) => [tool, starter, thread])).toEqual([
      ['spawn_agent', undefined, undefined],
      ['spawn_agent', undefined, undefined],
      ['Shell', '1:4', 'ta'],
      ['Shell', '1:3', 'tb'],
    ]);
    // Among its own rows a call has neither.
    const [, own] = subagentRows(atOnce, { call: 2, threads: ['ta'] }, ENDED);
    expect(own).toMatchObject({ tool: 'Shell', starter: undefined, thread: undefined });
  });

  it('goes on in a later turn, whose rows name it', () => {
    const later = attemptLog([
      happened('agent', {}, { facts: { call_id: 'told' } }),
      { kind: 'answer', parent: 1, agent: 1, ...open },
      text('From before', { parent: 2, agent: 1, ...of('told') }),
      call('commandExecution', 'ls', 'a', { parent: 2, agent: 1, ...of('told') }),
      text('Main'),
    ]);
    expect(texts(turnRows([later], ENDED))).toEqual(['Shell ls', 'message: Main']);
    expect(turnRows([later], ENDED)[0]).toMatchObject({ starter: '1:1', thread: 'told' });
    // The call that started it has a number of an earlier attempt, which is no span here.
    expect(texts(subagentRows(later, { call: 40, threads: ['told'] }, ENDED))).toEqual([
      'message: From before',
      'Shell ls',
    ]);
  });
});

describe('the row of a span', () => {
  /** `attempt` after records about its span `no`. */
  function after(
    attempt: AttemptLog,
    no: number,
    ...records: Partial<Parameters<typeof apply>[1]>[]
  ): AttemptLog {
    const told = records.map((record) => ({ no, ...record }) as Parameters<typeof apply>[1]);
    const change = (span: ToldSpan) => told.reduce((held, record) => apply(held, record)!, span);
    const spans = attempt.spans.map((span) => (span.no === no ? change(span) : span));
    return { ...attempt, spans };
  }

  const attempt = live([
    call('Bash', 'npm test', null, open),
    text('Checking', open),
    call('Read', 'a.ts', 'body'),
  ]);
  const rows = turnRows([attempt], RUNNING);
  /** Which rows are new objects. */
  const drawn = (next: AttemptLog, turn = RUNNING) =>
    turnRows([next], turn).map((row, at) => row !== rows[at]);

  it('is new only where something was said of it', () => {
    expect(drawn({ ...attempt })).toEqual([false, false, false]);
    expect(drawn(after(attempt, 2, { record: 'grow', text: '.' }))).toEqual([false, true, false]);
    expect(drawn(after(attempt, 1, { record: 'end', output: 'ok' }))).toEqual([true, false, false]);
  });

  it('is the same while a call prints, since what it prints is not in it', () => {
    const printed = after(attempt, 1, { record: 'grow', text: 'step 1\n' });
    expect(printed.spans[0].output).toBe('step 1\n');
    expect(drawn(printed)).toEqual([false, false, false]);
    expect(drawn(after(printed, 1, { record: 'grow', text: 'step 2\n' }))).toEqual([
      false,
      false,
      false,
    ]);
  });

  it('is new when a call returns and its work goes on', () => {
    const returned = after(attempt, 1, {
      record: 'note',
      facts: { task_id: 'b7', returned_ms: 200 },
    });
    expect(drawn(returned)).toEqual([true, false, false]);
    expect(turnRows([returned], RUNNING)[0]).toMatchObject({ resultState: 'received' });
  });

  it('is new when the turn ends only where that says more of it', () => {
    // A Stop says nothing of a call that still runs.
    expect(drawn(attempt, { ...RUNNING, cancel_requested: true })).toEqual([false, false, false]);
    expect(drawn({ ...attempt, status: 'finished' }, STOPPED)).toEqual([true, true, false]);
    expect(turnRows([{ ...attempt, status: 'finished' }], STOPPED)[0]).toMatchObject({
      resultState: 'not_recorded',
      stoppedByOwner: true,
    });
  });

  it('is in the same list while neither the attempts nor the turn change', () => {
    const attempts = [attempt];
    expect(turnRows(attempts, RUNNING)).toBe(turnRows(attempts, { ...RUNNING }));
    expect(turnRows(attempts, ENDED)).not.toBe(turnRows(attempts, RUNNING));
  });
});
