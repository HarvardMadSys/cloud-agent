import { describe, expect, it } from 'vitest';

import type { ComputeAllocation, ComputeServerSnapshot } from '@/lib/api/compute';
import { allocationFields, hostFields, nodeAddress } from '@/test/compute';

import { currentServers } from './serverStatus';

function allocation(over: Partial<ComputeAllocation>): ComputeAllocation {
  return {
    ...allocationFields,
    id: 'alloc-1',
    name: 'cloudlab-a',
    provider_id: 'cloudlab',
    state: 'ready',
    external_id: 'exp-1',
    expires_at: '2026-12-27T12:00:00Z',
    observed_at: '2026-12-21T12:00:00Z',
    revision: 1,
    allowed_actions: [],
    blocked_reasons: [],
    nodes: [{ ...nodeAddress, id: 'node-1', name: 'node-1', hosts: ['compute-a'] }],
    policy: {} as ComputeAllocation['policy'],
    ...over,
  };
}

const host = (
  name: string,
  status: string,
  over: Partial<ComputeServerSnapshot['hosts'][number]> = {},
): ComputeServerSnapshot['hosts'][number] => ({
  ...hostFields,
  host: name,
  compute_node_id: null,
  allocation_id: null,
  retained_groups: 0,
  status,
  ...over,
});

describe('the current servers, as the inventory lists them', () => {
  it('names managed servers by their allocation, leaving released ones out', () => {
    const inventory: ComputeServerSnapshot = {
      allocations: [
        allocation({}),
        allocation({ id: 'alloc-2', name: 'gone', state: 'terminated', nodes: [] }),
      ],
      hosts: [host('compute-a', 'online', { allocation_id: 'alloc-1' })],
      active_host: null,
      observed_at: '2026-12-21T12:00:00Z',
    };
    expect(currentServers(inventory, undefined)).toEqual([
      {
        key: 'alloc-1',
        name: 'cloudlab-a',
        status: 'Online',
        expiresAt: '2026-12-27T12:00:00Z',
        words: 'cloudlab-a exp-1 node-1 compute-a',
      },
    ]);
  });

  it("groups servers added by hand by the pool's physical name, one per enrollment otherwise", () => {
    const inventory: ComputeServerSnapshot = {
      allocations: [],
      hosts: [
        host('gpu-box', 'online'),
        host('gpu-box-kata', 'online'),
        host('lab-2', 'draining', { removal_pending: true }),
        host('lab-3', 'online', { allows_new_groups: false }),
      ],
      active_host: null,
      observed_at: '2026-12-21T12:00:00Z',
    };
    const groups = [
      {
        name: 'gpu-box',
        host: { host: 'gpu-box-kata' },
        members: [{ host: 'gpu-box' }, { host: 'gpu-box-kata' }],
      },
    ];
    expect(currentServers(inventory, groups)).toEqual([
      {
        key: 'gpu-box-kata',
        name: 'gpu-box',
        status: 'online',
        expiresAt: null,
        words: 'gpu-box gpu-box gpu-box-kata',
      },
      {
        key: 'lab-2',
        name: 'lab-2',
        status: 'removing',
        expiresAt: null,
        words: 'lab-2 lab-2',
      },
      {
        key: 'lab-3',
        name: 'lab-3',
        status: 'Not accepting new sandboxes',
        expiresAt: null,
        words: 'lab-3 lab-3',
      },
    ]);
  });

  it('leaves out a server added by hand once all its hosts were removed', () => {
    const inventory: ComputeServerSnapshot = {
      allocations: [],
      hosts: [host('gone', 'disabled'), host('box', 'disabled'), host('box-kata', 'offline')],
      active_host: null,
      observed_at: '2026-12-21T12:00:00Z',
    };
    const groups = [
      {
        name: 'box',
        host: { host: 'box-kata' },
        members: [{ host: 'box' }, { host: 'box-kata' }],
      },
    ];
    expect(currentServers(inventory, groups).map(({ name }) => name)).toEqual(['box']);
  });
});
