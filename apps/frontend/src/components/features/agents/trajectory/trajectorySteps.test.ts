import { describe, expect, it, vi } from 'vitest';

import type { AttemptLog, TrajectoryRecord } from '@/lib/trajectory/spans';
import {
  NO_TRAJECTORY,
  ofTurns,
  withHead,
  withRead,
  withRecords,
  type Trajectory,
} from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { attemptLog, call, headOf, text } from '@/test/trajectories';
import { createStepsReader, type StepTurn, type TrajectoryStep } from './trajectorySteps';

const row = (turn: number, fields: Partial<StepTurn> = {}): StepTurn =>
  jobRow({
    id: `ajob_${turn}`,
    turn_no: turn,
    state: 'succeeded',
    current_attempt_id: turn,
    task_prompt: `Prompt ${turn}`,
    created_at: null,
    ...fields,
  });

const logOf = (
  turn: number,
  spans: Parameters<typeof attemptLog>[0],
  fields: Partial<AttemptLog> = {},
) => attemptLog(spans, { job_id: `ajob_${turn}`, turn_no: turn, attempt_id: turn, ...fields });

const held = (...logs: AttemptLog[]) => withRead(NO_TRAJECTORY, logs);
const keys = (steps: TrajectoryStep[]) => steps.map(({ key }) => key);
const MADE = [text('I will build it.'), call('Bash', { command: 'make' }, 'made')];
const OPEN = { state: 'open' } as const;

/** Each step of `steps` as whether it is the object it was among `before`. */
const kept = (before: TrajectoryStep[], steps: TrajectoryStep[]) =>
  steps.map((step) => before.includes(step));

describe('the steps of a conversation', () => {
  it('come by turn, whatever order the turns were read in', () => {
    const trajectory = held(logOf(3, [text('Three.')]), logOf(1, [text('One.')]));
    const steps = createStepsReader()(trajectory, [row(3), row(1), row(2)]);
    expect(steps.map(({ turnNo, stepNo, detail }) => [turnNo, stepNo, detail])).toEqual([
      [1, 1, 'Prompt 1'],
      [1, 2, 'One.'],
      // It waits: nobody has taken it yet.
      [2, 1, 'Prompt 2'],
      [3, 1, 'Prompt 3'],
      [3, 2, 'Three.'],
    ]);
  });

  it('hold the turns whose rows were not read, without their prompts', () => {
    const inherited = logOf(1, MADE, { job_id: 'ajob_of_the_original' });
    const steps = createStepsReader()(held(logOf(2, [text('Two.')]), inherited), [row(2)]);
    expect(steps.map(({ jobId, stepNo, kind }) => [jobId, stepNo, kind])).toEqual([
      ['ajob_of_the_original', 1, 'assistant'],
      ['ajob_of_the_original', 2, 'tool'],
      ['ajob_2', 1, 'user'],
      ['ajob_2', 2, 'assistant'],
    ]);
  });

  it('are none of a conversation that has not begun', () => {
    expect(createStepsReader()(NO_TRAJECTORY, [])).toEqual([]);
    // A turn whose only attempt was taken back has no turn number to stand at.
    expect(createStepsReader()(new Map([['ajob_1', []]]), [])).toEqual([]);
  });
});

describe('reading them again', () => {
  it('makes nothing anew when nothing changed', () => {
    const read = createStepsReader();
    const trajectory = held(logOf(1, MADE), logOf(2, MADE));
    const before = read(trajectory, [row(1), row(2), row(3)]);
    // The page gets new row objects from every poll.
    const polled = [row(1), { ...row(2), title: 'New title' }, row(3)];
    const after = read(new Map(trajectory), polled);
    expect(kept(before, after)).toEqual(Array(7).fill(true));
  });

  it('reads no span of a turn that gained nothing', () => {
    let reads = 0;
    const first = logOf(1, MADE);
    const spans = first.spans.map(
      (span) =>
        new Proxy(span, {
          get(target, name) {
            reads += 1;
            return Reflect.get(target, name);
          },
        }),
    );
    const trajectory = held({ ...first, spans }, logOf(2, []));
    const read = createStepsReader();
    read(trajectory, [row(1), row(2)]);
    expect(reads).toBeGreaterThan(0);

    reads = 0;
    const next = withRead(trajectory, [logOf(2, MADE)]);
    expect(read(next, [row(1), row(2)])).toHaveLength(6);
    expect(reads).toBe(0);
  });

  it('keeps every step of a running turn that says the same', () => {
    const read = createStepsReader();
    const spans = [...MADE, text('It is ma', OPEN)];
    const trajectory = held(logOf(1, MADE), logOf(2, spans, { status: 'running' }));
    const rows = [row(1), row(2, { state: 'running' })];
    const before = read(trajectory, rows);

    const grow = { record: 'grow', attempt_id: 2, seq: 4, no: 3, text: 'de.' } as const;
    const after = read(withRecords(trajectory, 'ajob_2', [grow]), rows);
    expect(keys(after)).toEqual(keys(before));
    expect(kept(before, after)).toEqual([true, true, true, true, true, true, false]);
    expect(after.at(-1)!.detail).toBe('It is made.');
  });

  it('writes out the arguments of a running turn’s calls once', () => {
    const read = createStepsReader();
    const input = { command: 'make' };
    let trajectory = held(
      logOf(1, [call('Bash', input, 'made'), text('It', OPEN)], { status: 'running' }),
    );
    const written = vi.spyOn(JSON, 'stringify');
    for (let seq = 3; seq < 9; seq += 1) {
      read(trajectory, [row(1, { state: 'running' })]);
      const grow = { record: 'grow', attempt_id: 1, seq, no: 2, text: ' is' } as const;
      trajectory = withRecords(trajectory, 'ajob_1', [grow]);
    }
    expect(written.mock.calls.filter(([value]) => value === input)).toHaveLength(1);
    written.mockRestore();
  });

  it('changes what the end of a turn changes, as its row tells of it', () => {
    const read = createStepsReader();
    const trajectory = held(
      logOf(1, [...MADE, call('Bash', {}, null, OPEN)], { status: 'running' }),
    );
    const before = read(trajectory, [row(1, { state: 'running' })]);
    const after = read(trajectory, [row(1, { state: 'failed' })]);
    expect(kept(before, after)).toEqual([true, true, true, false]);
    expect([before.at(-1)!.status, after.at(-1)!.status]).toEqual(['waiting', 'not_recorded']);
  });

  it('tells a stop from another cancellation, and takes the prompt that the row has now', () => {
    const read = createStepsReader();
    const count = { kind: 'event', name: 'error', output: '1 tool call failed' } as const;
    const trajectory = held(logOf(1, [count]));
    // A row can name a later attempt, or none once its claim was released.
    const rows = [
      {},
      { cancel_requested: true },
      { current_attempt_id: 9 },
      { current_attempt_id: null },
    ];
    const outcomes = rows.map(
      (fields) => read(trajectory, [row(1, { state: 'cancelled', ...fields })]).at(-1)!.labelKey,
    );
    expect(outcomes).toEqual(['runCancelled', 'runStopped', 'toolErrors', 'toolErrors']);
    expect(read(trajectory, [row(1, { task_prompt: 'Edited' })])[0].inputText).toBe('Edited');
  });

  it('keeps the keys and the objects of later turns when earlier ones are read', () => {
    const read = createStepsReader();
    const late = held(logOf(2, MADE));
    const before = read(late, [row(2)]);
    const after = read(withRead(late, [logOf(1, MADE)]), [row(1), row(2)]);
    expect(kept(before, after)).toEqual([false, false, false, true, true, true]);
  });

  it('forgets a turn that is gone, and makes it again when it comes back', () => {
    const read = createStepsReader();
    const both = held(logOf(1, MADE), logOf(2, MADE));
    const before = read(both, []);
    expect(keys(read(ofTurns(both, new Set(['ajob_2'])), []))).toEqual(['2:1', '2:2']);
    expect(kept(before, read(both, []))).toEqual([false, false, true, true]);
  });

  it('starts a new attempt after the one it replaces, whose steps stay', () => {
    const read = createStepsReader();
    const rows = [row(1, { state: 'running' })];
    const running = held(logOf(1, [...MADE, text('It', OPEN)], { status: 'running' }));
    const before = read(running, rows);
    const turn = { job_id: 'ajob_1', turn_no: 1 };
    const head = headOf(logOf(1, []));
    const replaced = withHead(running, turn, { ...head, status: 'superseded' });
    const next = withHead(replaced, turn, {
      ...head,
      attempt_id: 8,
      attempt_no: 2,
      status: 'running',
    });
    const after = read(
      withRecords(next, 'ajob_1', [
        { record: 'open', attempt_id: 8, seq: 1, no: 1, kind: 'text', output: 'Again.' },
      ]),
      rows,
    );
    expect(after.map(({ key, stepNo, status }) => [key, stepNo, status])).toEqual([
      ['user:ajob_1', 1, 'recorded'],
      ['1:1', 2, 'completed'],
      ['1:2', 3, 'completed'],
      ['1:3', 4, 'recorded'],
      ['8:1', 5, 'waiting'],
    ]);
    expect(kept(before, after)).toEqual([true, true, true, false, false]);
  });
});

describe('a turn as it streams', () => {
  type Told = TrajectoryRecord extends infer One
    ? One extends TrajectoryRecord
      ? Omit<One, 'seq' | 'attempt_id'>
      : never
    : never;

  /** Every record of a turn that thinks, starts a subagent, is told more and answers. */
  const TOLD: Told[] = [
    { record: 'open', no: 0, kind: 'attempt' },
    { record: 'open', no: 1, kind: 'event', name: 'started', state: 'done' },
    { record: 'open', no: 2, kind: 'event', name: 'workspace_preparing' },
    { record: 'end', no: 2 },
    { record: 'open', no: 3, kind: 'answer' },
    { record: 'open', no: 4, kind: 'thinking', parent: 3 },
    { record: 'grow', no: 4, text: 'Where ' },
    { record: 'grow', no: 4, text: 'is it?' },
    { record: 'end', no: 4 },
    { record: 'open', no: 5, kind: 'tool', name: 'Task', parent: 3, input: { prompt: 'Look' } },
    { record: 'end', no: 3, facts: { output_tokens: 9 } },
    { record: 'open', no: 6, kind: 'answer', agent: 5 },
    { record: 'open', no: 7, kind: 'text', parent: 6, agent: 5, output: 'Looking' },
    { record: 'end', no: 7, output: 'Looking.' },
    { record: 'end', no: 6 },
    { record: 'open', no: 8, kind: 'message', state: 'done', input: 'Be quick' },
    { record: 'end', no: 5, output: 'There.' },
    { record: 'note', no: 5, window: { started_at: '2026-08-19T10:00:00Z', duration_ms: 9 } },
    { record: 'open', no: 9, kind: 'event', name: 'api_retry', state: 'done' },
    { record: 'open', no: 10, kind: 'answer' },
    { record: 'open', no: 11, kind: 'text', parent: 10 },
    { record: 'grow', no: 11, text: 'It is thre' },
    { record: 'grow', no: 11, text: 'It is there.', reset: true },
    { record: 'end', no: 11 },
    { record: 'end', no: 10 },
    { record: 'open', no: 12, kind: 'event', name: 'result', state: 'done' },
  ];

  it('reads after each record as it does when it is read at once', () => {
    const read = createStepsReader();
    const rows = [row(1, { state: 'running' })];
    let trajectory: Trajectory = held(logOf(1, [], { status: 'running' }));
    let steps = read(trajectory, rows);
    TOLD.forEach((told, index) => {
      const record = { ...told, attempt_id: 1, seq: index + 1 } as TrajectoryRecord;
      trajectory = withRecords(trajectory, 'ajob_1', [record]);
      const next = read(trajectory, rows);
      expect(next).toEqual(createStepsReader()(trajectory, rows));
      // A record is of one step, and changes at most the answer and the call it belongs to.
      const changed = steps.filter((step) => !next.includes(step));
      expect(changed.length, JSON.stringify(told)).toBeLessThanOrEqual(2);
      steps = next;
    });
    expect(steps.filter(({ diagnostic }) => !diagnostic).map(({ detail }) => detail)).toEqual([
      'Prompt 1',
      'Where is it?',
      '{"prompt":"Look"}',
      'Looking.',
      'Be quick',
      'It is there.',
    ]);
  });
});
