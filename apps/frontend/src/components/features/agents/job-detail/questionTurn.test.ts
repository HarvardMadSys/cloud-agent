import { describe, expect, it } from 'vitest';

import { jobRow } from '@/test/agentJobs';
import { questionTurnOf } from './questionTurn';

const SHOWN = {
  id: 'job-2',
  threadId: 'thread-a',
  turnNo: 2,
  currentAttemptId: 7,
  state: 'running' as const,
};

function turn(fields: Parameters<typeof jobRow>[0]) {
  return jobRow({
    thread_id: 'thread-a',
    state: 'running',
    cancel_requested: false,
    current_attempt_id: 11,
    native_state: 'ready',
    ...fields,
  });
}

describe('questionTurnOf', () => {
  it('answers the turn on screen while it runs with its context', () => {
    expect(questionTurnOf(SHOWN, [], false)).toEqual({ id: 'job-2', attemptId: 7, active: true });
  });

  it('keeps the turn on screen but inactive once it stops running or loses its context', () => {
    expect(questionTurnOf({ ...SHOWN, state: 'done' }, [], false)).toEqual({
      id: 'job-2',
      attemptId: 7,
      active: false,
    });
    expect(questionTurnOf(SHOWN, [], true)).toEqual({ id: 'job-2', attemptId: 7, active: false });
  });

  it('keeps the turn on screen when no later turn of its conversation exists', () => {
    const turns = [
      turn({ id: 'job-1', turn_no: 1 }),
      turn({ id: 'job-2', turn_no: 2 }),
      turn({ id: 'other-9', turn_no: 9, thread_id: 'thread-b' }),
    ];
    expect(questionTurnOf(SHOWN, turns, false)).toEqual({
      id: 'job-2',
      attemptId: 7,
      active: true,
    });
  });

  it("answers the conversation's latest turn once it is later than the one on screen", () => {
    const turns = [turn({ id: 'job-3', turn_no: 3 }), turn({ id: 'job-4', turn_no: 4 })];
    expect(questionTurnOf({ ...SHOWN, state: 'done' }, turns, true)).toEqual({
      id: 'job-4',
      attemptId: 11,
      active: true,
    });
  });

  it('marks the later turn inactive when it is not running, is being stopped or lost its session', () => {
    for (const fields of [
      { state: 'succeeded' as const },
      { cancel_requested: true },
      { native_state: 'lost' as const },
    ]) {
      expect(questionTurnOf(SHOWN, [turn({ id: 'job-3', turn_no: 3, ...fields })], false)).toEqual({
        id: 'job-3',
        attemptId: 11,
        active: false,
      });
    }
  });
});
