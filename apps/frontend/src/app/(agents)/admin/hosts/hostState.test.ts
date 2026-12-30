import { describe, expect, it } from 'vitest';

import type { AgentRunnerHost } from '@/lib/api/admin';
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

describe('the order of the hosts', () => {
  it('is by the name of the server, then by id, however lately each was heard', () => {
    const named = (host: string, server?: string) =>
      runnerHost({ host, labels: server ? { physical_host: server } : {} });
    const heard = [
      named('b-2', 'oak-10'),
      named('zed'),
      named('b-1', 'oak-10'),
      named('c', 'oak-2'),
    ];
    const order = (hosts: typeof heard) =>
      knownHosts({ hosts, observedAt: null }, null).map(({ host }) => host);
    expect(order(heard)).toEqual(['c', 'b-1', 'b-2', 'zed']);
    expect(order([...heard].reverse())).toEqual(order(heard));
  });
});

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

  it('is that of a host which has just registered again, whose report from before is over', () => {
    const before = { status: 'offline', last_heartbeat_at: at(-3600), seconds_since_seen: 3600 };
    const again = { status: 'enrolling', last_heartbeat_at: null, seconds_since_seen: 2 };
    const read = (pool: typeof before | typeof again, poolAt: number, listed: typeof pool) => {
      const { status, last_heartbeat_at } = listed;
      const servers = inventory(10, serverHost('elm', status, { last_heartbeat_at }));
      const hosts = knownHosts(
        { hosts: [runnerHost({ host: 'elm', ...pool })], observedAt: at(poolAt) },
        servers,
      );
      return [hosts[0], withPool(servers, hosts).hosts[0]].map((host) => host.status);
    };
    expect(read(before, 0, again)).toEqual(['enrolling', 'enrolling']);
    expect(read(again, 20, before)).toEqual(['enrolling', 'enrolling']);
  });

  it('has the time of the last report from the newer read, which has none after a registration', () => {
    // Both read it from one record, where nothing but a registration takes it away.
    const told = (pool: string | null, poolAt: number, listed: string | null) => {
      const servers = inventory(1000, serverHost('elm', 'offline', { last_heartbeat_at: listed }));
      const host = runnerHost({ host: 'elm', status: 'offline', last_heartbeat_at: pool });
      const hosts = knownHosts({ hosts: [host], observedAt: at(poolAt) }, servers);
      return [hosts, withPool(servers, hosts).hosts].map(([{ status, last_heartbeat_at }]) => [
        status,
        last_heartbeat_at,
      ]);
    };
    const both = (time: string | null) => [
      ['offline', time],
      ['offline', time],
    ];
    expect(told(at(0), 990, at(0))).toEqual(both(at(0)));
    expect(told(at(0), 1010, at(0))).toEqual(both(at(0)));
    // It has reported for the first time since the older read.
    expect(told(null, 500, at(800))).toEqual(both(at(800)));
    expect(told(at(1200), 1500, null)).toEqual(both(at(1200)));
    // It has registered again since the older read, and never reported.
    expect(told(at(0), 500, null)).toEqual(both(null));
    expect(told(null, 1500, at(0))).toEqual(both(null));
  });

  it('comes with the age of the last word from the same read', () => {
    const heard = (pool: Partial<AgentRunnerHost>, last_heartbeat_at: string | null, read = 130) =>
      knownHosts(
        { hosts: [runnerHost({ host: 'elm', ...pool })], observedAt: at(100) },
        inventory(read, serverHost('elm', 'online', { last_heartbeat_at })),
      )[0].heardSecondsAgo;
    const silent = { last_heartbeat_at: at(-500), seconds_since_seen: 600 };
    expect(heard(silent, at(125))).toBe(5);
    expect(heard(silent, at(-500))).toBe(630);
    expect(heard(silent, at(-500), 90)).toBe(600);
    // It has registered since the pool was read, and before that it had: neither has a report.
    expect(heard(silent, null)).toBe(30);
    expect(heard({ last_heartbeat_at: null, seconds_since_seen: 40 }, null)).toBe(70);
  });

  it('counts the silence by the read that gives the state', () => {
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
