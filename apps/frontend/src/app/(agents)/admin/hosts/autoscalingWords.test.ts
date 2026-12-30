import { describe, expect, it } from 'vitest';

import { autoscalingMember, autoscalingPool } from '@/test/autoscaling';

import {
  lastDecision,
  memberNotes,
  poolReasons,
  poolServers,
  poolState,
  REFUSED,
  UNSET,
} from './autoscalingWords';

const GENERAL = 'The autoscaling action was refused by the current durable policy.';
const stopped = (code: string) =>
  autoscalingPool(
    {},
    {
      blocker_code: code,
      blocker_message: GENERAL,
      last_decision: { action: 'blocked', reason: code },
    },
  );

it('takes the controller to have stopped after ten minutes without a look', () => {
  const after = (seconds: number) =>
    poolState(
      autoscalingPool({}, { observed_at: new Date(Date.now() - seconds * 1000).toISOString() }),
    ).state;
  expect(after(10 * 60 - 5)).toBe('On');
  expect(after(10 * 60 + 5)).toBe('Not working');
});

it('goes by the time of the server in the answer, whatever the clock of the browser says', () => {
  const pool = autoscalingPool({}, { observed_at: '2026-10-11T12:00:00Z' });
  const answered = (after: string) => ({ ...pool, observed_at: `2026-10-11T12:${after}:00Z` });
  // The browser's is far from both.
  expect(poolState(answered('01')).state).toBe('On');
  expect(poolReasons(answered('01'))).toEqual([]);
  expect(poolState(answered('12'))).toMatchObject({
    state: 'Not working',
    why: 'Last looked 12m ago',
  });
});

describe('a step that was refused', () => {
  it('says each reason in a sentence, and in a few words on the figure', () => {
    for (const code of Object.keys(REFUSED)) {
      const pool = stopped(code);
      const [reason, ...more] = poolReasons(pool);
      expect(more).toEqual([]);
      expect(reason).toMatch(/^[A-Z].*\.$/);
      expect(reason).not.toContain(GENERAL);
      expect(`${reason} ${poolState(pool).why}`).not.toContain('_');
      expect(poolState(pool)).toMatchObject({ tone: 'error', state: 'Stopped' });
      expect(lastDecision(pool)).toBe('Refused');
      // The note of a figure is one line, also on a phone.
      expect(poolState(pool).why!.length).toBeLessThanOrEqual(22);
    }
  });

  it('shows the code of a reason it does not know', () => {
    const pool = stopped('autoscaling_something_new');
    expect(poolReasons(pool)).toEqual([`${GENERAL} (autoscaling_something_new)`]);
    expect(poolState(pool).why).toBe('Last step refused');
  });

  it('is not a token that its account needs again', () => {
    const pool = stopped('account_needs_token');
    expect(poolState(pool)).toMatchObject({ state: 'Stopped', why: 'Account needs token' });
    // The controller's sentence names the account.
    expect(poolReasons(pool)).toEqual([GENERAL]);
    expect(lastDecision(pool)).toBe('No new server');
  });

  it('is not one that waits for an administrator', () => {
    const pool = stopped('acquire_blocked');
    expect(poolReasons(pool)).toEqual([GENERAL]);
    expect(lastDecision(pool)).toBe('No new server');
  });
});

it('marks what waits for an administrator otherwise than what failed', () => {
  for (const code of ['failed_servers', 'acquire_blocked', 'retire_unknown', 'placement_pinned'])
    expect(poolState(stopped(code))).toMatchObject({ tone: 'warning', state: 'Stopped' });
});

describe('a limit that is not confirmed', () => {
  it('is told of with each reason', () => {
    // Also of a server that is being added, and of one that an operation of it has stopped.
    for (const state of ['active', 'provisioning', 'blocked'] as const)
      for (const blocker_code of [...Object.keys(UNSET), 'autoscaling_inactive']) {
        const status = { allocation_id: 'a', host: 'a', desired_slots: 6, applied_slots: 6 };
        const pool = autoscalingPool({}, { slot_status: [{ ...status, blocker_code }] });
        const [server] = poolServers({ ...pool, members: [autoscalingMember('a', state)] });
        const [note] = memberNotes(server);
        expect(note).toMatch(/^Its limit is not (confirmed|checked)\b.*\.$/);
        expect(note).not.toContain('_');
      }
  });
});
