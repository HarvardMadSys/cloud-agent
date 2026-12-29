import { expect, it } from 'vitest';

import type { AdminAuditLogEntry } from '@/lib/api/admin';

import { host, managed, pool } from '../servers/poolTestFixtures';
import { endOf, removedServers } from './removedServers';

const row = (over: Partial<AdminAuditLogEntry>) =>
  ({
    id: 1,
    created_at: '2026-12-19T09:02:00Z',
    target_type: 'compute_server',
    target_id: 'resource-a',
    outcome: 'done',
    result: null,
    details: {},
    ...over,
  }) as AdminAuditLogEntry;
const ended = managed({ state: 'terminated', desired_state: 'absent' });

it('lists the servers that ended, and the hosts removed from the others', () => {
  const own = ended.nodes.flatMap(({ hosts }) => hosts)[0];
  const listed = removedServers(
    [ended, managed({ id: 'b', name: 'birch', nodes: [{ ...ended.nodes[0], hosts: ['one'] }] })],
    pool([own, 'one', 'fir'].map((name) => host({ host: name, status: 'disabled' }))).hosts,
    null,
  );
  expect(listed.map(({ name, source }) => [name, source])).toEqual([
    [ended.name, ended.provider_id],
    ['one', 'Host of birch'],
    ['fir', 'Own server'],
  ]);
});

it('says why each is out of use, and by whom where the log has it', () => {
  const server = { name: 'a', source: '', allocation: ended };
  const refused = row({ id: 2, outcome: 'refused' });
  expect(endOf(server, [refused, row({})])).toMatchObject({ why: 'Released', by: { id: 1 } });
  expect(endOf(server, [])).toEqual({ why: 'Released', at: null, by: null });

  const expires_at = '2026-12-04T00:00:00Z';
  const over = { ...server, allocation: managed({ state: 'terminated', expires_at }) };
  expect(endOf(over, [])).toEqual({ why: 'Lease ended', at: expires_at, by: null });

  const fir = { name: 'fir', source: '', host: 'fir' };
  const removed = row({ id: 3, target_type: 'host', target_id: 'fir' });
  expect(endOf(fir, [row({}), removed])).toMatchObject({ why: 'Removed', by: { id: 3 } });
});
