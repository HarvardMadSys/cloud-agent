import { describe, expect, it } from 'vitest';

import type { ComputeAllocation, ComputeServerSnapshot } from '@/lib/api/compute';
import { allocationFields, hostFields, nodeAddress } from '@/test/compute';

import {
  currentServers,
  existingServers,
  existingServerStatus,
  hostsStatus,
  isBeingCreated,
  sandboxesOn,
  serverStatus,
  serverWarning,
} from './serverStatus';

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

describe('a server whose creation is not done', () => {
  const REASON = 'CloudLab has no free node of this type.';
  const creation = (
    state: NonNullable<ComputeAllocation['creation']>['state'],
    over: Partial<NonNullable<ComputeAllocation['creation']>> = {},
  ) =>
    allocation({
      state: 'pending',
      nodes: [],
      observed_at: null,
      creation: {
        id: 'op-1',
        kind: 'acquire',
        state,
        message: REASON,
        blocked_reasons: [],
        can_retry: true,
        ...over,
      },
      // About its lease and release, which matter less.
      blocked_reasons: [{ code: 'unmanaged_scope', message: 'Resource lifecycle is not managed.' }],
    });

  it.each([
    [creation('failed'), 'Setup stopped', `${REASON} Retry the setup, or remove the server.`],
    [creation('blocked'), 'Setup stopped', `${REASON} Retry the setup, or remove the server.`],
    [creation('failed', { can_retry: false }), 'Setup stopped', `${REASON} Remove the server.`],
    [
      creation('unknown', { message: 'No answer came' }),
      'Setup unconfirmed',
      'No answer came. A machine may exist at the provider: look at the operation before you remove the server.',
    ],
    // At the provider, which has made no machine.
    [
      creation('blocked', { blocked_reasons: [{ code: 'rejected', message: 'Token refused.' }] }),
      'Setup stopped',
      'Token refused. Retry the setup once the reason is dealt with, or remove the server.',
    ],
    [
      {
        ...creation('blocked', { blocked_reasons: [{ code: 'kvm', message: 'KVM is required.' }] }),
        nodes: allocation({}).nodes,
      },
      'Setup stopped',
      'KVM is required. Fix the server, then retry the setup.',
    ],
    [
      creation('failed', { kind: 'import', message: '' }),
      'Import stopped',
      'Retry the import, or remove the server.',
    ],
  ])('says that it stopped, why, and what can be done (%#)', (server, status, warning) => {
    expect(serverStatus(server, [])).toBe(status);
    expect(serverWarning(server, [])).toBe(warning);
    expect(isBeingCreated(server, [])).toBe(false);
  });

  it('says that it goes on while it does', () => {
    const server = creation('waiting');
    expect(serverStatus(server, [])).toBe('Creating');
    expect(serverWarning(server, [])).toBe('Resource lifecycle is not managed.');
    expect(isBeingCreated(server, [])).toBe(true);
  });

  it('goes by its hosts once one of them takes sandboxes, whatever they did before', () => {
    const server = allocation({ creation: creation('blocked').creation });
    const heard = { last_heartbeat_at: '2026-12-29T00:00:00Z' };
    for (const silent of [
      // Written down before the agent was installed.
      host('compute-a', 'enrolling', { last_heartbeat_at: null }),
      // It reported, and a later check of the setup failed.
      host('compute-a', 'online', { ...heard, allows_new_groups: false }),
      host('compute-a', 'offline', heard),
    ]) {
      expect(serverStatus(server, [silent])).toBe('Setup stopped');
      expect(serverWarning(server, [silent])).toContain(REASON);
    }
    const online = host('compute-a', 'online', heard);
    expect(serverStatus(server, [online])).toBe('Online');
    expect(serverWarning(server, [online])).toBeUndefined();
    // Short of room for a while, it has been set up all the same.
    const full = { ...online, new_sandbox_error: 'no memory left in /dev/shm' };
    expect(serverStatus(server, [full])).toBe('Not accepting new sandboxes');
    expect(serverWarning(server, [full])).toBeUndefined();
  });

  it('is told of one added by hand also where the inventory cannot be read', () => {
    const members = [{ host: 'one', status: 'online', new_sandbox_error: 'no memory left' }];
    const [server] = existingServers([], null, [{ name: 'box', host: members[0], members }]);
    expect(existingServerStatus(server)).toBe('Not accepting new sandboxes');
  });

  it('goes by what the hosts say of new sandboxes too', () => {
    const full = { ...host('one', 'online'), new_sandbox_error: 'no memory left in /dev/shm' };
    const cleared = { ...host('two', 'online'), new_sandbox_error: '' };
    expect(hostsStatus([full])).toBe('Not accepting new sandboxes');
    expect(hostsStatus([full, cleared])).toBe('Partly online');
    expect(existingServerStatus(full)).toBe('Not accepting new sandboxes');
    expect(existingServerStatus(cleared)).toBe('online');
    // What is worse is said first.
    expect(existingServerStatus({ ...full, status: 'offline' })).toBe('offline');
  });

  it('says that it goes once its release waits', () => {
    // The control plane sends no creation from then on.
    const server = { ...creation('failed'), creation: null, desired_state: 'absent' } as const;
    expect(serverStatus(server, [])).toBe('Release requested');
    expect(isBeingCreated(server, [])).toBe(false);
  });
});

it('adds up the sandboxes of a server’s hosts, or says nothing where they are not counted', () => {
  const counted = (id: string, running_sandboxes: number, stopped_sandboxes: number) =>
    host(id, 'online', { retained_groups: 9, running_sandboxes, stopped_sandboxes });
  expect(sandboxesOn([counted('one', 2, 1), counted('two', 1, 0)])).toEqual({
    running: 3,
    stopped: 1,
  });
  expect(sandboxesOn([])).toEqual({ running: 0, stopped: 0 });
  // As a control plane of an earlier version answers, while the two are updated.
  const { running_sandboxes: _, ...earlier } = counted('old', 2, 1);
  expect(sandboxesOn([counted('one', 2, 1), earlier])).toBeNull();
});
