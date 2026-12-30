import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { AttemptLog, Trajectory, TrajectoryRecord } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY, withHead, withRead, withRecords } from '@/lib/trajectory/trajectory';
import { jobRow } from '@/test/agentJobs';
import { answer, attemptLog, call, headOf, ownerMessage, text } from '@/test/trajectories';
import { createSteerReader } from './steerReader';
import { createStepsReader, type StepTurn } from './trajectorySteps';
import { stepsOfTurn } from './turnSteps';

vi.mock('./turnSteps', async (importOriginal) => {
  const original = await importOriginal<typeof import('./turnSteps')>();
  return { ...original, stepsOfTurn: vi.fn(original.stepsOfTurn) };
});

beforeEach(() => {
  vi.mocked(stepsOfTurn).mockClear();
});

const ROW = jobRow({ id: 'ajob_1', state: 'running', current_attempt_id: 1 });
const CALL = call('Bash', { command: 'make' }, 'made');

type Told = TrajectoryRecord extends infer One
  ? One extends TrajectoryRecord
    ? Omit<One, 'attempt_id' | 'seq'>
    : never
  : never;

/** The number as Trajectory gives it to the message's step. */
const inTrajectory = (trajectory: Trajectory, rows: StepTurn[], key: string) =>
  createStepsReader()(trajectory, rows).find((step) => step.key === key)?.steer?.duringStep ?? null;

/** Follows a turn from `log` by `records`, and gives the message's number after each. */
function follow(log: AttemptLog, records: Told[], message: string, rows: StepTurn[] = [ROW]) {
  const read = createSteerReader();
  let held = withRead(NO_TRAJECTORY, [log]);
  const numbers = [read(held, rows, message)];
  records.forEach((record, index) => {
    const next = { ...record, attempt_id: log.attempt_id, seq: log.seq + index + 1 };
    held = withRecords(held, log.job_id, [next as TrajectoryRecord]);
    numbers.push(read(held, rows, message));
    expect(numbers.at(-1)).toBe(inTrajectory(held, rows, message));
  });
  return { read, held, numbers };
}

const running = (spans: Parameters<typeof attemptLog>[0], fields: Partial<AttemptLog> = {}) =>
  attemptLog(spans, { status: 'running', ...fields });

describe('the step a message sent into a running turn arrived during', () => {
  it('is none without a step before it, and for a message that is not there', () => {
    const read = createSteerReader();
    const held = withRead(NO_TRAJECTORY, [running([ownerMessage('Wait'), CALL])]);

    expect(read(held, [ROW], '1:1')).toBeNull();
    expect(read(held, [ROW], '1:9')).toBeNull();
    expect(read(held, [ROW], '7:1')).toBeNull();
  });

  it('is read once, however much the turn does after it', () => {
    const log = running([CALL, CALL, ownerMessage('Also lint')]);
    const read = createSteerReader();
    let held = withRead(NO_TRAJECTORY, [log]);
    // The prompt is step 1.
    expect(read(held, [ROW], '1:3')).toBe(3);
    for (let seq = 4; seq < 40; seq += 1) {
      const record = { record: 'open', attempt_id: 1, seq, no: seq, kind: 'tool' } as const;
      held = withRecords(held, 'ajob_1', [record]);
      // Each poll brings the turn's row as a new object.
      expect(read(held, [{ ...ROW }], '1:3')).toBe(3);
    }
    expect(stepsOfTurn).toHaveBeenCalledTimes(1);
  });

  it('goes back when the answer it came into ends without a word', () => {
    const open = { state: 'open' } as const;
    const [begun] = answer(2, []);
    const log = running([CALL, { ...begun, ...open }, ownerMessage('Also lint')]);
    const end: Told = { record: 'end', no: 2, state: 'done' };
    const next: Told = { record: 'open', no: 4, kind: 'tool', state: 'done' };

    expect(follow(log, [end, next], '1:3').numbers).toEqual([3, 2, 2]);
  });

  it('counts the answer it came into for what the answer says after it', () => {
    const [begun] = answer(2, []);
    const log = running([CALL, begun, ownerMessage('Also lint')]);
    const said: Told = { record: 'open', no: 4, kind: 'text', parent: 2 };
    const grown: Told = { record: 'grow', no: 4, text: 'Sure.' };

    expect(follow(log, [said, grown], '1:3').numbers).toEqual([2, 2, 3]);
  });

  it('counts an answer that was cut short only while the turn runs', () => {
    const [begun] = answer(2, []);
    const log = running([CALL, { ...begun, state: 'open' }, ownerMessage('Also lint')]);
    const { read, held } = follow(log, [], '1:3');
    const over = withHead(held, log, { ...headOf(log), status: 'finished' });
    const rows = [{ ...ROW, state: 'failed' as const }];

    expect(read(held, [ROW], '1:3')).toBe(3);
    expect(read(over, rows, '1:3')).toBe(2);
    expect(inTrajectory(over, rows, '1:3')).toBe(2);
  });

  it('moves on when the prompt or an earlier attempt of the turn is read after it', () => {
    const read = createSteerReader();
    const second = running([CALL, ownerMessage('Also lint')], { attempt_id: 2 });
    let held = withRead(NO_TRAJECTORY, [second]);
    expect(read(held, [], '2:2')).toBe(1);
    expect(read(held, [ROW], '2:2')).toBe(2);

    held = withRead(held, [attemptLog([CALL, text('Half')], { attempt_id: 1 })]);
    expect(read(held, [ROW], '2:2')).toBe(4);
    expect(inTrajectory(held, [ROW], '2:2')).toBe(4);
  });

  it('keeps the numbers of two messages apart', () => {
    const spans = [CALL, ownerMessage('Wait'), CALL, ownerMessage('Go on')];
    const read = createSteerReader();
    const held = withRead(NO_TRAJECTORY, [running(spans)]);

    // The first message is a step too.
    expect([read(held, [ROW], '1:2'), read(held, [ROW], '1:4')]).toEqual([2, 4]);
  });
});
