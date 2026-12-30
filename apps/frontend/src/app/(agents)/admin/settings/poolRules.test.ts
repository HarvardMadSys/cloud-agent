import { describe, expect, it } from 'vitest';

import type { Change, SettingValue, ValueRef } from '@/components/features/admin/values/types';
import { idOf } from '@/components/features/admin/values/words';
import type { ComputeConnection } from '@/lib/api/compute';
import { connectionFields } from '@/test/compute';
import { configurationOf } from '@/test/settings';

import { catalogueOf, savedIn, type ServerChoices } from './catalogue';
import { accountWith, keepsDefaults, poolField, unfitPool } from './poolRules';

const account = (id: string, provider_id: string, rest: Partial<ComputeConnection> = {}) =>
  ({
    ...connectionFields,
    id,
    name: id,
    provider_id,
    status: 'verified',
    ...rest,
  }) as ComputeConnection;

const SERVERS: ServerChoices = {
  names: new Map(),
  available: null,
  connections: [account('lab', 'cloudlab'), account('tacc', 'chameleon')],
  setups: [],
  folders: { cloudlab: '/mydata' },
};

/** The pool with `states` saved and `entered` typed, both named by document and key. */
function pool(
  states: Record<string, string | number | boolean> = {},
  entered: Record<string, SettingValue> = {},
) {
  const configuration = configurationOf(
    Object.fromEntries(Object.entries(states).map(([key, value]) => [key, { value }])),
  );
  const catalogue = catalogueOf(configuration, SERVERS);
  const savedOf = (field: (typeof catalogue.fields)[number]) =>
    savedIn(configuration, catalogue, SERVERS, field).value;
  const fieldOf = (key: string, document = 'autoscaling') =>
    catalogue.fields.find((field) => idOf(field) === idOf({ document, key }))!;
  const valueOf = ({ document, key }: ValueRef) => {
    const field = fieldOf(key, document);
    return entered[`${document}/${key}`] ?? (field && savedOf(field));
  };
  const resolve = poolField(catalogue, SERVERS, savedOf);
  return {
    valueOf,
    fieldOf,
    resolved: (key: string) => resolve(fieldOf(key), valueOf),
    along: (key: string, to: SettingValue | null | undefined) =>
      accountWith(catalogue, savedOf, fieldOf(key), to).map(([{ key: other }, value]) => [
        other,
        value,
      ]),
  };
}

const change = (key: string, to: SettingValue | null, document = 'autoscaling'): Change => ({
  document,
  key,
  from: '',
  to,
  revision: 1,
});

describe('a setting of the pool', () => {
  it('has the saved default of new servers, and the one that is entered for them', () => {
    const saved = { 'compute/cloudlab.duration': 168 };
    expect(pool(saved).resolved('cloudlab.duration').default).toBe(168);
    const typed = pool(saved, { 'compute/cloudlab.duration': 24 });
    expect(typed.resolved('cloudlab.duration').default).toBe(24);
    expect(typed.resolved('cloudlab.group').default).toBe('');
  });

  it('offers the accounts of the provider that is chosen', () => {
    const offered = (saved: Record<string, string>, entered = {}) =>
      pool(saved, entered)
        .resolved('connection_id')
        .choices?.map(({ label }) => label);
    expect(offered({})).toEqual(['Not set', 'lab']);
    expect(
      offered({ 'autoscaling/connection_id': 'lab' }, { 'autoscaling/provider_id': 'chameleon' }),
    ).toEqual(['Not set', 'tacc']);
    expect(offered({ 'autoscaling/connection_id': 'gone' })).toEqual([
      'Not set',
      'lab',
      'An account that is no longer saved',
    ]);
  });

  it('says that there are fewer setups than servers while the pool is on', () => {
    const states = { 'autoscaling/max_hosts': 3, 'autoscaling/enabled': true };
    expect(pool(states).resolved('deployment_profiles').warn?.(['a'])).toBe(
      'Up to 3 servers need 3 setups, and the list has 1.',
    );
    const off = pool({ ...states, 'autoscaling/enabled': false });
    expect(off.resolved('deployment_profiles').warn?.(['a'])).toBeNull();
  });

  it('names the folder that each new server of the provider prepares', () => {
    expect(pool().resolved('sandbox_storage_path').unset).toBe(
      '/mydata, prepared by each new server',
    );
    const other = pool({}, { 'autoscaling/provider_id': 'chameleon' });
    expect(other.resolved('sandbox_storage_path').unset).toBe(
      other.fieldOf('sandbox_storage_path').unset,
    );
  });
});

it('gives up the account with its provider, and brings it back with it', () => {
  const { along } = pool({ 'autoscaling/connection_id': 'lab' });
  expect(along('provider_id', 'chameleon')).toEqual([['connection_id', null]]);
  expect(along('provider_id', 'cloudlab')).toEqual([['connection_id', undefined]]);
  expect(along('provider_id', undefined)).toEqual([['connection_id', undefined]]);
  expect(along('max_hosts', 2)).toEqual([]);
});

describe('the change that stores the defaults of new servers', () => {
  const on = { 'autoscaling/enabled': true };
  const duration = change('cloudlab.duration', 24, 'compute');
  it.each<[string, Record<string, SettingValue>, Change[], string | undefined]>([
    ['the switch', on, [change('max_hosts', 2), change('enabled', true)], 'enabled'],
    [
      'the provider',
      on,
      [change('max_hosts', 2), change('provider_id', 'chameleon')],
      'provider_id',
    ],
    ['any other of a pool that is on', on, [duration, change('max_hosts', 2)], 'max_hosts'],
    ['none while the pool is off', {}, [change('max_hosts', 2)], undefined],
    ['none without a change of the pool', on, [duration], undefined],
  ])('is %s', (_name, entered, changes, key) => {
    expect(keepsDefaults(changes, pool({}, entered).valueOf)?.key).toBe(key);
  });
});

describe('what does not fit together', () => {
  const refused = (entered: Record<string, SettingValue>) => {
    const changes = Object.entries(entered).map(([key, value]) => change(key, value));
    const named = Object.entries(entered).map(([key, value]) => [`autoscaling/${key}`, value]);
    return unfitPool(changes, pool({}, Object.fromEntries(named)).valueOf);
  };
  const at = (key: string) => idOf({ document: 'autoscaling', key });

  it('is said at the setting to correct', () => {
    expect(refused({ min_hosts: 2 })).toEqual({
      [at('min_hosts')]: 'Fewest servers must not be more than Most servers.',
    });
    expect(Object.keys(refused({ 'renewal_policy.stop_claims_before_seconds': 7200 }))).toEqual([
      at('renewal_policy.stop_claims_before_seconds'),
    ]);
    expect(refused({ 'renewal_policy.enabled': true })).toEqual({
      [at('renewal_policy.reason')]: 'Enter the reason given to the provider.',
    });
    expect(Object.keys(refused({ 'cloudlab.bindings': '[1]' }))).toEqual([at('cloudlab.bindings')]);
  });

  it('is nothing where all fits', () => {
    expect(
      refused({ min_hosts: 1, max_hosts: 1, 'cloudlab.bindings': '{"disk": "nvme"}' }),
    ).toEqual({});
  });
});
