import { describe, expect, it } from 'vitest';

import type { ComputeConnection, ComputeSetup } from '@/lib/api/compute';

import { cloudLabSshKey, connections } from '../../hosts/computeTestFixtures';
import { tokensNeeded } from './connectionStates';
import {
  accountChoices,
  setupChoices,
  setupsInWords,
  setupsMissing,
  sshKeyChoices,
} from './references';

const account = (id: string, over: Partial<ComputeConnection> = {}): ComputeConnection => ({
  ...connections[0],
  id,
  name: id,
  provider_id: 'cloudlab',
  status: 'verified',
  ...over,
});

const setup = (id: string, over: Partial<ComputeSetup> = {}): ComputeSetup => ({
  id,
  label: `Label of ${id}`,
  revision: 1,
  automatic: true,
  ready: true,
  pending: false,
  deployment_sha: null,
  created_at: null,
  servers: [],
  autoscaling: false,
  removable: true,
  control_plane: null,
  ...over,
});

describe('accountChoices', () => {
  const saved = [
    account('lab'),
    account('new', { status: 'unverified' }),
    account('old', { status: 'rejected' }),
    account('moved', { status: 'needs_token' }),
    account('testbed', { provider_id: 'chameleon' }),
    account('key', { provider_id: 'existing_ssh' }),
  ];

  it('lists those of the provider, and says why one cannot be chosen', () => {
    expect(accountChoices(saved, 'cloudlab', 'lab')).toEqual([
      { value: 'lab', label: 'lab' },
      { value: 'new', label: 'new (not checked)', name: 'new', disabled: true },
      { value: 'old', label: 'old (refused)', name: 'old', disabled: true },
      { value: 'moved', label: 'moved (token needed)', name: 'moved', disabled: true },
    ]);
    expect(accountChoices(saved, 'chameleon', '').map(({ value }) => value)).toEqual(['testbed']);
  });

  it('names the saved one that is gone, once the accounts are read', () => {
    expect(accountChoices(saved, 'cloudlab', 'gone').at(-1)).toEqual({
      value: 'gone',
      label: 'An account that is no longer saved',
    });
    expect(accountChoices(null, 'cloudlab', 'gone')).toEqual([{ value: 'gone', label: 'gone' }]);
    expect(accountChoices(null, 'cloudlab', '')).toEqual([]);
  });
});

it('names the accounts that wait for their tokens', () => {
  const moved = (id: string) => account(id, { status: 'needs_token' });
  expect(tokensNeeded([account('lab'), account('old', { status: 'rejected' })])).toBeNull();
  expect(tokensNeeded([account('lab'), moved('elm')])).toBe('elm needs its token again.');
  expect(tokensNeeded([moved('elm'), moved('oak')])).toBe(
    '2 accounts need their tokens again: elm, oak.',
  );
});

describe('sshKeyChoices', () => {
  it('lists the keys alone, and names the saved one that is gone', () => {
    const saved = [account('lab'), { ...cloudLabSshKey, id: 'key', name: 'servers' }];
    expect(sshKeyChoices(saved, 'gone').map(({ value }) => value)).toEqual(['key', 'gone']);
    expect(sshKeyChoices(saved, 'gone')[1].label).toBe('A key that is no longer saved');
  });
});

describe('setupChoices', () => {
  const taken = { servers: [{ id: 'a', name: 'willow' }], removable: false };

  it('says why a setup cannot be chosen', () => {
    const setups = [
      setup('one'),
      setup('two', { ready: false }),
      setup('three', { ready: false, pending: true }),
      setup('four', taken),
      setup('five', { ...taken, autoscaling: true }),
    ];
    expect(setupChoices(setups, [])).toEqual([
      { value: 'one', label: 'Label of one' },
      { value: 'two', label: 'Label of two (not ready)', name: 'Label of two', disabled: true },
      {
        value: 'three',
        label: 'Label of three (being prepared)',
        name: 'Label of three',
        disabled: true,
      },
      {
        value: 'four',
        label: 'Label of four (used by willow)',
        name: 'Label of four',
        disabled: true,
      },
      { value: 'five', label: 'Label of five' },
    ]);
  });

  it('keeps those of the list that are gone, once the setups are read', () => {
    expect(setupChoices([setup('one')], ['one', 'gone'])).toEqual([
      { value: 'one', label: 'Label of one' },
      { value: 'gone', label: 'gone (no longer saved)', name: 'gone', disabled: true },
    ]);
    expect(setupChoices(null, ['one'])).toEqual([{ value: 'one', label: 'one' }]);
  });
});

it('tells setups with the same name apart by their IDs, and leaves the others alone', () => {
  const used = { autoscaling: true, servers: [{ id: 'a', name: 'willow' }] };
  const setups = [
    setup('auto-1a', { label: 'Server 1', ...used }),
    setup('auto-2b', { label: 'Server 2' }),
    setup('auto-3c', { label: 'Server 1' }),
    setup('auto-4d', { label: 'Server 1', ready: false }),
  ];
  expect(setupChoices(setups, []).map(({ label }) => label)).toEqual([
    'Server 1 · auto-1a',
    'Server 2',
    'Server 1 · auto-3c',
    'Server 1 · auto-4d (not ready)',
  ]);
  expect(setupsInWords(['auto-1a'], 1, setups)).toBe(
    '1 chosen, 1 needed. In use now: Server 1 · auto-1a (willow).',
  );
});

describe('setupsMissing', () => {
  it('compares the list with the most servers', () => {
    expect(setupsMissing(['a', 'b'], 2)).toBeNull();
    expect(setupsMissing([], Number.NaN)).toBeNull();
    expect(setupsMissing(['a', 'b'], 6)).toBe('Up to 6 servers need 6 setups, and the list has 2.');
    expect(setupsMissing([], 1)).toBe('Up to 1 server needs 1 setup, and the list has none.');
  });
});
