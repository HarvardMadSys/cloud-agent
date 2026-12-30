// The codes come from the control plane, so they are read from its source: one that is added there
// without words here fails.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

import { autoscalingMember, autoscalingPool } from '@/test/autoscaling';

import { lastDecision, memberNotes, poolReasons, poolServers, poolState } from './autoscalingWords';

const python = (path: string) =>
  readFileSync(join(process.cwd(), '../backend/cloud_agent', path), 'utf8');
const store = python('storage/repositories/compute/autoscaling.py');
const controller = python('application/compute_autoscale.py');

/** The source of a function, up to the next one. */
function body(source: string, name: string): string {
  const [, rest] = source.split(new RegExp(`\\bdef ${name}\\b`));
  return rest.split(/\n(?: {4})?(?:async )?def /)[0];
}
const found = (source: string, pattern: RegExp) =>
  [...source.matchAll(pattern)].map(([, code]) => code);
const codesOf = (names: string[], source: string, pattern: RegExp) => [
  ...new Set(names.flatMap((name) => found(body(source, name), pattern))),
];

/** The control plane reads the pool again after these, and records nothing. */
const STALE_VIEW = ['autoscaling_runtime_conflict', 'revision_conflict'];
const refused = [
  ...codesOf(
    [
      'create_autoscale_allocation_operation',
      'queue_autoscale_retire',
      '_require_verified_connections',
      '_decided_policy',
    ],
    store,
    /ConflictCode\.([A-Z_]+)/g,
  ).map((code) => code.toLowerCase()),
  'idempotency_conflict',
  'action_refused',
].filter((code) => !STALE_VIEW.includes(code));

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

it('takes the controller to have stopped as soon as the control plane does', () => {
  const [gap] = found(
    python('application/compute_pool_readiness.py'),
    /_WATCH_GAP = timedelta\(minutes=(\d+)\)/g,
  ).map(Number);
  const after = (seconds: number) =>
    poolState(
      autoscalingPool({}, { observed_at: new Date(Date.now() - seconds * 1000).toISOString() }),
    ).state;
  expect(after(gap * 60 - 5)).toBe('On');
  expect(after(gap * 60 + 5)).toBe('Not working');
});

describe('a step that was refused', () => {
  it('has words for each reason that the control plane records', () => {
    expect(refused).toContain('autoscaling_profile_unavailable');
    expect(refused).toContain('autoscaling_member_not_idle');
    expect(refused.length).toBeGreaterThan(12);
    for (const code of refused) {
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

  it('is not one that waits for an administrator', () => {
    const pool = stopped('acquire_blocked');
    expect(poolReasons(pool)).toEqual([GENERAL]);
    expect(lastDecision(pool)).toBe('No new server');
  });
});

describe('a limit that is not confirmed', () => {
  const codes = [
    ...codesOf(['_slot_fence', '_slot_host_refusal'], store, /return "([a-z_]+)"/g),
    ...codesOf(['apply_cloudlab_autoscaling_slot_target'], store, /"refused", "([a-z_]+)"/g),
    ...codesOf(['_host_slot_target', '_size_owned_hosts'], controller, /blocker = "([a-z_]+)"/g),
    ...found(python('domain/slot_limit.py'), /return None, "([a-z_]+)"/g),
  ];

  it('has words for each reason that the control plane gives', () => {
    expect(codes).toContain('autoscaling_member_not_ready');
    expect(codes).toContain('autoscaling_capacity_changed');
    expect(codes).toContain('host_launch_error');
    expect(codes).toContain('capacity_below_minimum');
    expect(codes).toContain('awaiting_host_apply');
    expect(codes.length).toBeGreaterThan(16);
    // Also of a server that is being added, and of one that an operation of it has stopped.
    for (const state of ['active', 'provisioning', 'blocked'] as const)
      for (const blocker_code of codes) {
        const status = { allocation_id: 'a', host: 'a', desired_slots: 6, applied_slots: 6 };
        const pool = autoscalingPool({}, { slot_status: [{ ...status, blocker_code }] });
        const [server] = poolServers({ ...pool, members: [autoscalingMember('a', state)] });
        const [note] = memberNotes(server);
        expect(note).toMatch(/^Its limit is not (confirmed|checked)\b.*\.$/);
        expect(note).not.toContain('_');
      }
  });
});
