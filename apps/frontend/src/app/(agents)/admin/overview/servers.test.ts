import { expect, it } from 'vitest';

import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeServerSnapshot } from '@/lib/api/compute';
import { allocation } from '@/test/adminOverview';
import { serverHost } from '@/test/compute';
import { runnerHost } from '@/test/runnerHost';
import { runnerPool } from '@/test/runnerPool';

import { serverItems } from './serverAttention';
import { overviewServers } from './servers';

const EMPTY: ComputeServerSnapshot = {
  allocations: [],
  hosts: [],
  active_host: null,
  observed_at: '2026-12-21T12:00:00Z',
};

const atOnce = (...hosts: Partial<AgentRunnerHost>[]) =>
  overviewServers(EMPTY, {
    pool: runnerPool({
      hosts: hosts.map((host, index) => runnerHost({ host: `h${index}`, ...host })),
    }),
    readAtMs: 0,
  }).turnsAtOnce;

it('adds up what the servers that report in run at once, or says nothing of an unmetered one', () => {
  expect(
    atOnce(
      { slots_total: 8 },
      // An administrator's lower limit counts before the host has taken it up.
      { slots_total: 8, slots_desired: 4 },
      { slots_total: 2, status: 'draining' },
      { slots_total: 16, status: 'offline' },
    ),
  ).toBe(14);
  expect(atOnce({ slots_total: 8 }, { slots_total: null })).toBeNull();
  expect(atOnce()).toBe(0);
});

it('counts the places of a server that went silent for as long as turns are running there', () => {
  const online = { slots_total: 8, slots_used: 3 };
  expect(atOnce(online, { slots_total: 2, slots_used: 1, status: 'offline' })).toBe(10);
  expect(atOnce(online, { slots_total: 2, slots_used: 0, status: 'offline' })).toBe(8);
});

it('has a server whose host refuses new sandboxes among those that need attention', () => {
  const read = (new_sandbox_error: string | null) =>
    overviewServers(
      {
        ...EMPTY,
        allocations: [allocation('elm')],
        hosts: [serverHost('one', 'online', { allocation_id: 'elm' }), serverHost('oak', 'online')],
      },
      {
        pool: runnerPool({
          execution_profile: 'trusted-v1',
          hosts: ['one', 'oak'].map((host) => runnerHost({ host, new_sandbox_error })),
        }),
        readAtMs: 0,
      },
    );
  const lines = (error: string | null) =>
    serverItems(read(error), { operations: [], pool: null, now: 0 }).map(({ text }) => text);
  expect(lines(null)).toEqual([]);
  expect(lines('no memory left in /dev/shm')).toEqual([
    'Server elm takes no new sandboxes',
    'Server oak takes no new sandboxes',
  ]);
});

it('takes the last word of any of a server’s agents', () => {
  const inventory = {
    ...EMPTY,
    allocations: [allocation('elm')],
    hosts: [
      serverHost('one', 'offline', {
        allocation_id: 'elm',
        last_heartbeat_at: '2026-12-21T10:00:00Z',
      }),
      serverHost('two', 'offline', {
        allocation_id: 'elm',
        last_heartbeat_at: '2026-12-21T11:00:00Z',
      }),
      serverHost('three', 'offline', { allocation_id: 'elm' }),
    ],
  };
  const [elm] = overviewServers(inventory, { pool: runnerPool(), readAtMs: 0 }).list;
  expect(elm).toMatchObject({ lastSeen: '2026-12-21T11:00:00Z', href: '/admin/servers/elm' });
});

it('says when an offline server was last heard, whichever read came last', () => {
  const seen = (poolAt: string, pool: string | null, servers: string | null) =>
    overviewServers(
      { ...EMPTY, hosts: [serverHost('elm', 'offline', { last_heartbeat_at: servers })] },
      {
        pool: runnerPool({
          execution_profile: 'trusted-v1',
          hosts: [runnerHost({ host: 'elm', status: 'offline', last_heartbeat_at: pool })],
          observed_at: poolAt,
        }),
        readAtMs: 0,
      },
    ).list[0].lastSeen;
  const [heard, before, after] = ['11:18:00', '11:59:55', '12:00:05'].map(
    (time) => `2026-12-21T${time}Z`,
  );
  expect(seen(before, heard, heard)).toBe(heard);
  expect(seen(after, heard, heard)).toBe(heard);
  // A host that has registered since the older read has no report to tell of.
  expect(seen(before, heard, null)).toBeNull();
  expect(seen(after, null, heard)).toBeNull();
});

it('calls a server what the newer of the two reads does, and offline once it is silent', () => {
  const status = (pool: [string, string], servers: [string, string], heard: string) =>
    overviewServers(
      {
        ...EMPTY,
        hosts: [serverHost('elm', servers[0], { last_heartbeat_at: heard })],
        observed_at: servers[1],
      },
      {
        pool: runnerPool({
          execution_profile: 'trusted-v1',
          hosts: [runnerHost({ host: 'elm', status: pool[0], last_heartbeat_at: heard })],
          observed_at: pool[1],
        }),
        readAtMs: 0,
      },
    ).list[0].status;
  const [first, second, late] = ['12:00:00', '12:00:05', '12:10:00'].map(
    (time) => `2026-12-21T${time}Z`,
  );
  expect(status(['draining', second], ['online', first], first)).toBe('paused');
  expect(status(['online', first], ['draining', second], first)).toBe('paused');
  expect(status(['online', late], ['online', first], first)).toBe('offline');
});
