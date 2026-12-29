import { expect, it } from 'vitest';

import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeServerSnapshot } from '@/lib/api/compute';
import { allocation } from '@/test/adminOverview';
import { serverHost } from '@/test/compute';
import { runnerHost } from '@/test/runnerHost';
import { runnerPool } from '@/test/runnerPool';

import { overviewServers } from './servers';

const EMPTY: ComputeServerSnapshot = {
  allocations: [],
  hosts: [],
  active_host: null,
  observed_at: '2026-12-21T12:00:00Z',
};

it('adds up what the servers that report in run at once, or says nothing of an unmetered one', () => {
  const atOnce = (...hosts: Partial<AgentRunnerHost>[]) =>
    overviewServers(EMPTY, {
      pool: runnerPool({
        hosts: hosts.map((host, index) => runnerHost({ host: `h${index}`, ...host })),
      }),
      readAtMs: 0,
    }).turnsAtOnce;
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
  expect(elm).toMatchObject({ lastSeen: '2026-12-21T11:00:00Z', href: '/admin/hosts?server=elm' });
});
