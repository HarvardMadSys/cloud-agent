import { describe, expect, it } from 'vitest';

import type { AdminSandbox } from '@/lib/api/adminSandboxes';
import { adminSandbox } from '@/test/adminSandboxes';

import {
  byIdle,
  cellsShown,
  doesActivity,
  kindOf,
  mapServers,
  type SandboxActivityFilter,
} from './sandboxKinds';

const quiet = { active_attempt_count: 0, active_operation_count: 0, last_incident: null };
const row = (id: string, over: Partial<AdminSandbox> = {}) => ({
  sandbox: adminSandbox(id, { ...quiet, ...over }),
  observedAtMs: 0,
});
const NONE = new Map<string, string>();

describe('what a sandbox does', () => {
  it('is one of four kinds, and not known while its server is silent', () => {
    const busy = row('b', { active_operation_count: 1 }).sandbox;
    const turn = row('t', { active_attempt_count: 2, active_operation_count: 1 }).sandbox;
    const idle = row('i').sandbox;
    expect([busy, turn, idle].map((one) => kindOf(one, false))).toEqual([
      'busy',
      'executing',
      'idle',
    ]);
    expect([busy, turn, idle].map((one) => kindOf(one, true))).toEqual(Array(3).fill('silent'));
  });

  it('is filtered by the same rule, so that the kinds add up; an incident stands apart', () => {
    const fleet = [
      row('turn', { active_attempt_count: 1 }).sandbox,
      row('busy', { active_operation_count: 1 }).sandbox,
      row('idle').sandbox,
      row('hurt', { last_incident: 'restarted' }).sandbox,
    ];
    const kept = (activity: SandboxActivityFilter, silent = false) =>
      fleet.filter((one) => doesActivity(one, activity, silent)).map(({ id }) => id);
    expect(kept('executing')).toEqual(['turn']);
    expect(kept('busy')).toEqual(['busy']);
    expect(kept('idle')).toEqual(['idle', 'hurt']);
    expect(kept('incident')).toEqual(['hurt']);
    expect(kept('silent')).toEqual([]);
    expect(kept('silent', true)).toHaveLength(4);
    expect(kept('idle', true)).toEqual([]);
    expect(kept('incident', true)).toEqual(['hurt']);
    expect(kept('all', true)).toHaveLength(4);
  });
});

describe('the map', () => {
  it('has incidents first, then turns, use, and the longest idle first', () => {
    const servers = mapServers(
      [
        row('new', { last_activity_at: '2026-12-29T12:00:00Z' }),
        row('old', { last_activity_at: '2026-12-20T12:00:00Z' }),
        row('busy', { active_operation_count: 1 }),
        row('turn', { active_attempt_count: 1 }),
        row('hurt', { last_incident: 'restarted' }),
      ],
      NONE,
    );
    const [server] = servers.values();
    expect(server.sandboxes.map(({ sandbox }) => sandbox.id)).toEqual([
      'hurt',
      'turn',
      'busy',
      'old',
      'new',
    ]);
    expect(server.counts).toEqual({ executing: 1, busy: 1, idle: 3, silent: 0 });
  });

  it('starts with the server that has the most idle, and counts none as idle on a silent one', () => {
    const on = (host: string, count: number) =>
      Array.from({ length: count }, (_, at) => row(`${host}-${at}`, { host }));
    const servers = mapServers(
      [...on('one', 1), ...on('three', 3), ...on('mute', 5)],
      new Map([['mute', 'Silent 4m']]),
    );
    expect(byIdle(servers)).toEqual(['three', 'one', 'mute']);
    expect(servers.get('mute')!.counts).toEqual({ executing: 0, busy: 0, idle: 0, silent: 5 });
  });

  it('folds what its lines do not hold, and leaves room to say how many', () => {
    expect(cellsShown(42, 14, 3)).toBe(42);
    expect(cellsShown(43, 14, 3)).toBe(40);
    expect(cellsShown(14, 14, 1)).toBe(14);
    expect(cellsShown(90, 14, 1)).toBe(12);
  });
});
