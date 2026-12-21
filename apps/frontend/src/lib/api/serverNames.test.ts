import { describe, expect, it, vi } from 'vitest';
import { getComputeServers } from './compute';

vi.mock('./compute', () => ({ getComputeServers: vi.fn() }));

describe('getServerNames', () => {
  it('names each host by the server that claims it, and leaves unclaimed hosts out', async () => {
    const { getServerNames } =
      await vi.importActual<typeof import('./serverNames')>('./serverNames');
    vi.mocked(getComputeServers).mockResolvedValue({
      allocations: [{ id: 'alloc-pot', name: 'pot' }],
      hosts: [
        { host: 'compute-pot', allocation_id: 'alloc-pot' },
        { host: 'compute-gone', allocation_id: null },
        { host: 'compute-stale', allocation_id: 'alloc-removed' },
      ],
      active_host: null,
      observed_at: '2026-12-21T00:00:00Z',
    } as never);
    const names = await getServerNames();
    expect([...names]).toEqual([['compute-pot', { name: 'pot', allocationId: 'alloc-pot' }]]);
  });
});
