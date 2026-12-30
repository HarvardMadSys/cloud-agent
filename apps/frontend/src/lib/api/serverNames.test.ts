import { expect, it } from 'vitest';
import { hostServers, serverNames } from './serverNames';

it('names each host by the server that claims it, and leaves unclaimed hosts out', () => {
  const names = serverNames({
    allocations: [{ id: 'alloc-pot', name: 'pot' }],
    hosts: [
      { host: 'compute-pot', allocation_id: 'alloc-pot' },
      { host: 'compute-gone', allocation_id: null },
      { host: 'compute-stale', allocation_id: 'alloc-removed' },
    ],
    active_host: null,
    observed_at: '2026-12-21T00:00:00Z',
  } as never);
  expect([...names]).toEqual([['compute-pot', { name: 'pot', allocationId: 'alloc-pot' }]]);
});

it('names every host as the Servers page does: by its server, else by what it reported', () => {
  const servers = hostServers({
    allocations: [{ id: 'alloc-pot', name: 'pot' }],
    hosts: [
      { host: 'compute-pot', allocation_id: 'alloc-pot', physical_host: 'machine-1' },
      { host: 'compute-box', allocation_id: null, physical_host: ' box ' },
      { host: 'compute-bare', allocation_id: null, physical_host: null },
    ],
    active_host: null,
    observed_at: '2026-12-21T00:00:00Z',
  } as never);
  expect(Object.fromEntries(servers)).toEqual({
    'compute-pot': { name: 'pot', allocationId: 'alloc-pot' },
    'compute-box': { name: 'box', allocationId: null },
    'compute-bare': { name: 'compute-bare', allocationId: null },
  });
});
