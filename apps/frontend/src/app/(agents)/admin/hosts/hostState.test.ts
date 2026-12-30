import { describe, expect, it } from 'vitest';

import type { ComputeServerSnapshot } from '@/lib/api/compute';
import { serverHost } from '@/test/compute';
import { runnerHost } from '@/test/runnerHost';

import { hostStatusLabel, isPaused } from './format';
import { knownHosts, withPool } from './hostState';

const NOON = Date.parse('2026-12-21T12:00:00Z');
const at = (seconds: number) => new Date(NOON + seconds * 1000).toISOString();

const inventory = (seconds: number, ...hosts: ComputeServerSnapshot['hosts']) => ({
  allocations: [],
  hosts,
  active_host: null,
  observed_at: at(seconds),
});

/** What the pages call one host, from the pool and from the inventory. */
function states(
  pool: { status: string; heard: number; read: number },
  servers: { status: string; heard: number; read: number },
) {
  const listed = inventory(
    servers.read,
    serverHost('elm', servers.status, { last_heartbeat_at: at(servers.heard) }),
  );
  const hosts = knownHosts(
    {
      hosts: [runnerHost({ host: 'elm', status: pool.status, last_heartbeat_at: at(pool.heard) })],
      observedAt: at(pool.read),
    },
    listed,
  );
  return [hosts, withPool(listed, hosts).hosts].map(([host]) => hostStatusLabel(host));
}

describe('the state of a host, of which two reads tell', () => {
  it('is what the newer read says, whichever of them it is', () => {
    const online = { status: 'online', heard: 0, read: 5 };
    expect(states(online, { status: 'draining', heard: 0, read: 15 })).toEqual([
      'paused',
      'paused',
    ]);
    expect(states({ status: 'draining', heard: 0, read: 15 }, online)).toEqual([
      'paused',
      'paused',
    ]);
  });

  it('is offline once the host has missed three heartbeats, before the control plane says so', () => {
    const says = (status: string, read: number) =>
      states({ status, heard: 0, read }, { status, heard: 0, read })[0];
    expect(says('online', 90)).toBe('online');
    expect(says('online', 91)).toBe('offline');
    expect(says('enrolling', 91)).toBe('offline');
  });

  it('counts the silence from the last word that either read knows of', () => {
    expect(
      states({ status: 'online', heard: 0, read: 5 }, { status: 'online', heard: 80, read: 100 }),
    ).toEqual(['online', 'online']);
    expect(
      states({ status: 'online', heard: 0, read: 600 }, { status: 'online', heard: 0, read: 5 }),
    ).toEqual(['offline', 'offline']);
  });

  it('says of a host held from new turns that it is silent, and still how it is held', () => {
    const paused = { status: 'draining', heard: 0, read: 3 * 3600 };
    expect(states(paused, paused)).toEqual(['paused · silent 3h', 'paused · silent 3h']);
    const [host] = knownHosts(
      {
        hosts: [runnerHost({ status: 'draining', last_heartbeat_at: at(0) })],
        observedAt: at(600),
      },
      null,
    );
    expect(isPaused(host)).toBe(true);
  });

  it('is told by the inventory alone where the pool does not have the host, or was not read', () => {
    const listed = inventory(
      600,
      serverHost('elm', 'online', { last_heartbeat_at: at(0) }),
      serverHost('oak', 'online', { last_heartbeat_at: at(590) }),
    );
    expect(withPool(listed, []).hosts.map(({ status }) => status)).toEqual(['offline', 'online']);
  });

  it('says nothing of the silence of a host that was never heard, or read at no known time', () => {
    const never = serverHost('elm', 'enrolling', { last_heartbeat_at: null });
    expect(withPool(inventory(600, never), []).hosts[0].status).toBe('enrolling');
    const [host] = knownHosts(
      { hosts: [runnerHost({ last_heartbeat_at: at(0) })], observedAt: null },
      null,
    );
    expect(host.status).toBe('online');
  });
});
