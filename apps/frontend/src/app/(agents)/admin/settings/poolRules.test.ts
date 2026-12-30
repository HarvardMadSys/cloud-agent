import { describe, expect, it } from 'vitest';

import type { Change, SettingValue, ValueRef } from '@/components/features/admin/values/types';
import { idOf } from '@/components/features/admin/values/words';
import type { ComputeConnection } from '@/lib/api/compute';
import { connectionFields } from '@/test/compute';
import { configurationOf } from '@/test/settings';

import { catalogueOf, savedIn, type ServerChoices } from './catalogue';
import { poolNeeds } from './poolNeeds';
import { accountWith, keepsDefaults, keepTheirs, poolField, unfitTogether } from './poolRules';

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
  setups: [
    {
      id: 'one',
      label: 'One',
      ready: true,
      autoscaling: true,
      servers: [{ id: '1', name: 'elm' }],
    },
    { id: 'two', label: 'Two', ready: true, autoscaling: false, servers: [] },
  ] as unknown as ServerChoices['setups'],
  folders: { cloudlab: '/mydata' },
};

/** The pool with `states` saved and `entered` typed, both named by document and key. */
function pool(
  states: Record<string, string | number | boolean> = {},
  entered: Record<string, SettingValue> = {},
  now: Partial<ServerChoices> = {},
) {
  const servers = { ...SERVERS, ...now };
  const configuration = configurationOf(
    Object.fromEntries(Object.entries(states).map(([key, value]) => [key, { value }])),
  );
  const catalogue = catalogueOf(configuration, servers);
  const savedOf = (field: (typeof catalogue.fields)[number]) =>
    savedIn(configuration, catalogue, servers, field).value;
  const fieldOf = (key: string, document = 'autoscaling') =>
    catalogue.fields.find((field) => idOf(field) === idOf({ document, key }))!;
  const valueOf = ({ document, key }: ValueRef) => {
    const field = fieldOf(key, document);
    return entered[`${document}/${key}`] ?? (field && savedOf(field));
  };
  const resolve = poolField(catalogue, servers, savedOf, poolNeeds);
  return {
    catalogue,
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

  it('says how many setups are chosen and needed, whether or not the pool is on', () => {
    for (const on of [true, false]) {
      const states = { 'autoscaling/max_hosts': 2, 'autoscaling/enabled': on };
      const { warn, note } = pool(states).resolved('deployment_profiles');
      expect(warn).toBeUndefined();
      expect(note?.(['one', 'two'])).toBe('2 chosen, 2 needed. In use now: One (elm).');
      expect(note?.([])).toBe('0 chosen, 2 needed. In use now: One (elm).');
      // The refusal at the list says it, since the number of servers is as it was.
      expect(note?.(['one'])).toBe('In use now: One (elm).');
      const more = pool(states, { 'autoscaling/max_hosts': 3 }).resolved('deployment_profiles');
      expect(more.note?.(['one'])).toBe('1 chosen, 3 needed. In use now: One (elm).');
    }
    const none = pool({}, {}, { setups: null }).resolved('deployment_profiles');
    expect(none.note?.([])).toBe('0 chosen, 0 needed.');
  });

  it('fixes the provider while the pool has servers, and says why', () => {
    const provider = (poolInUse: boolean | null) =>
      pool({}, {}, { poolInUse }).resolved('provider_id');
    expect(provider(true).readOnly).toBe('Remove every server of the pool first');
    expect(provider(false).readOnly).toBeUndefined();
    expect(provider(null).readOnly).toBeUndefined();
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
    const { catalogue, valueOf } = pool({}, Object.fromEntries(named));
    return unfitTogether(changes, catalogue, valueOf);
  };
  const at = (key: string) => idOf({ document: 'autoscaling', key });

  it('is said at the setting to correct', () => {
    expect(refused({ min_hosts: 2 })).toEqual({
      [at('min_hosts')]: 'Must not be more than Most servers, which is 0.',
    });
    expect(refused({ 'renewal_policy.stop_claims_before_seconds': 7200 })).toEqual({
      [at('renewal_policy.stop_claims_before_seconds')]:
        'Must not be longer than Refuse sandboxes before the end, which is 30 minutes.',
    });
    expect(refused({ 'renewal_policy.enabled': true })).toEqual({
      [at('renewal_policy.reason')]: 'Enter the reason given to the provider.',
    });
    expect(Object.keys(refused({ 'cloudlab.bindings': '[1]' }))).toEqual([at('cloudlab.bindings')]);
  });

  it('is said of more servers than there are setups, on or off', () => {
    expect(refused({ max_hosts: 2, deployment_profiles: ['one'] })).toEqual({
      [at('max_hosts')]: 'Needs 2 server setups.',
    });
    expect(refused({ max_hosts: 1 })).toEqual({ [at('max_hosts')]: 'Needs 1 server setup.' });
  });

  it('is nothing where all fits', () => {
    expect(
      refused({
        min_hosts: 1,
        max_hosts: 1,
        deployment_profiles: ['one'],
        'cloudlab.bindings': '{"disk": "nvme"}',
      }),
    ).toEqual({});
  });
});

describe('who keeps the earlier values of new servers', () => {
  const changed = (...names: string[]) =>
    names.map((name) => {
      const [document, key] = name.split('/');
      return { document, key } as Change;
    });
  /** With a value of its own for every CloudLab setting, or for none. */
  const said = (names: string[], own = false, told = true) => {
    const configuration = configurationOf();
    return keepTheirs(changed(...names), catalogueOf(configuration, SERVERS), ({ key }) =>
      told ? !own || key.startsWith('chameleon.') : undefined,
    );
  };
  const SERVERS_KEEP = 'Servers already added keep theirs.';

  it('is said where a value of new servers is changed', () => {
    expect(said(['compute/cloudlab.duration'])).toBe(SERVERS_KEEP);
    expect(said(['autoscaling/cloudlab.duration', 'application/site.app_name'])).toBe(SERVERS_KEEP);
    expect(said(['application/site.app_name', 'autoscaling/max_hosts'])).toBeNull();
    expect(said([])).toBeNull();
  });

  it('names auto-scaling where it has a value of its own, which the save leaves', () => {
    expect(said(['compute/cloudlab.duration'], true)).toBe(
      'Servers already added keep theirs, and so does auto-scaling.',
    );
    expect(said(['compute/cloudlab.duration', 'autoscaling/cloudlab.duration'], true)).toBe(
      SERVERS_KEEP,
    );
    // Auto-scaling has no such setting.
    expect(said(['compute/ssh_connection_id'], true)).toBe(SERVERS_KEEP);
  });

  it('says nothing of auto-scaling where the control plane does not tell what follows', () => {
    expect(said(['compute/cloudlab.duration'], true, false)).toBe(SERVERS_KEEP);
  });
});
