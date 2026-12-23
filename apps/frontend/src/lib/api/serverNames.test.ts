import { expect, it } from 'vitest';
import { serverNames } from './serverNames';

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
