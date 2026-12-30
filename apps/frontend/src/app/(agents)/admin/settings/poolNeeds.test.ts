import { describe, expect, it } from 'vitest';

import type { SettingValue, ValueRef } from '@/components/features/admin/values/types';
import { configurationOf } from '@/test/settings';

import { catalogueOf, type ServerChoices } from './catalogue';
import { poolNeeds } from './poolNeeds';

const connection = (id: string, provider_id: string, status = 'verified') => ({
  id,
  name: id,
  provider_id,
  status,
});
const setup = (id: string, ready = true) => ({ id, label: id, ready, pending: false, servers: [] });
const READ = {
  names: new Map(),
  available: null,
  connections: [connection('lab', 'cloudlab'), connection('key', 'existing_ssh')],
  setups: [setup('one'), setup('two')],
} as unknown as ServerChoices;
const UNREAD: ServerChoices = { names: new Map(), available: null };

/** All that the pool needs. */
const READY: Record<string, SettingValue> = {
  'autoscaling/provider_id': 'cloudlab',
  'autoscaling/connection_id': 'lab',
  'autoscaling/max_hosts': 1,
  'autoscaling/deployment_profiles': ['one'],
  'autoscaling/cloudlab.project': 'project-a',
  'autoscaling/cloudlab.profile_project': 'project-a',
  'autoscaling/cloudlab.profile_name': 'profile-a',
  'autoscaling/cloudlab.ssh_username': 'ada',
  'compute/ssh_connection_id': 'key',
  'servers/active_host': '',
};

/** What is still needed: where it leads, what it says, and whether it may be solved by now. */
function needed(values: Record<string, SettingValue> = {}, servers: ServerChoices = READ) {
  const all = { ...READY, ...values };
  const catalogue = catalogueOf(configurationOf(), servers);
  const valueOf = ({ document, key }: ValueRef) => all[`${document}/${key}`];
  return poolNeeds(catalogue, servers, valueOf).map(({ field, place, message, unsure = false }) => [
    place ? place.href : field?.label,
    message,
    unsure,
  ]);
}

describe('what auto-scaling needs before it can be on', () => {
  it('is nothing once all is chosen, also before the rest is read', () => {
    expect(needed()).toEqual([]);
    expect(needed({}, UNREAD)).toEqual([]);
  });

  it('is told with the setting or the page where each is solved', () => {
    const nothing = Object.fromEntries(Object.keys(READY).map((key) => [key, '']));
    const from = { 'autoscaling/provider_id': 'cloudlab', 'autoscaling/max_hosts': 0 };
    expect(needed({ ...nothing, ...from, 'servers/active_host': 'elm' })).toEqual([
      ['Account', 'Choose the one that auto-scaling uses.', false],
      ['SSH key', 'Choose the one that new servers accept.', false],
      ['Most servers', 'Allow one server or more.', false],
      ['Server setups', 'Up to 1 server needs 1 setup, and the list has none.', false],
      ['Project', 'Auto-scaling needs a value.', false],
      ['Template project', 'Auto-scaling needs a value.', false],
      ['Template name', 'Auto-scaling needs a value.', false],
      ['SSH user', 'Auto-scaling needs a value.', false],
      ['Start on', 'New sandboxes start on one chosen server. Choose Any server.', false],
    ]);
  });

  it('leads to the accounts where the provider has none', () => {
    const none = { 'autoscaling/connection_id': '', 'autoscaling/provider_id': 'chameleon' };
    expect(needed({ ...none, 'autoscaling/chameleon.ssh_username': 'cc' })).toEqual([
      [
        '/admin/settings/servers/cloud-accounts?add=chameleon',
        'Add one for auto-scaling to use.',
        false,
      ],
    ]);
  });

  it('leads to Server setup where no other one can be chosen', () => {
    const three = { 'autoscaling/max_hosts': 3 };
    const message = 'Up to 3 servers need 3 setups, and the list has';
    expect(needed(three)).toEqual([['Server setups', `${message} 1.`, false]]);
    const both = { ...three, 'autoscaling/deployment_profiles': ['one', 'two'] };
    expect(needed(both)).toEqual([['/admin/settings/servers/setup', `${message} 2.`, false]]);
  });

  it('may be solved by now where another read said it', () => {
    const servers = {
      ...READ,
      connections: [connection('lab', 'cloudlab', 'rejected')],
      setups: [setup('one', false)],
      providers: ['existing_ssh'],
      keepsCredentials: false,
    } as unknown as ServerChoices;
    expect(needed({}, servers)).toEqual([
      ['/admin/settings#compute_encryption_key', 'Auto-scaling needs a value.', true],
      ['/admin/settings#compute.cloudlab_api_url', 'Auto-scaling needs a value.', true],
      ['/admin/settings/servers/cloud-accounts', 'Check lab first.', true],
      ['/admin/settings/servers/ssh-keys', 'The one that is chosen is no longer saved.', true],
      ['/admin/settings/servers/setup', 'one is not ready.', true],
    ]);
  });

  it('asks for the token of an account whose provider has another address now', () => {
    const accounts = [connection('lab', 'cloudlab', 'needs_token'), READ.connections![1]];
    const servers = { ...READ, connections: accounts } as unknown as ServerChoices;
    expect(needed({}, servers)).toEqual([
      ['/admin/settings/servers/cloud-accounts?edit=lab', 'Enter the token of lab again.', true],
    ]);
  });

  it('names a chosen setup by its ID too where another has its name', () => {
    const same = [setup('one', false), setup('two')].map((one) => ({ ...one, label: 'Server 1' }));
    const servers = { ...READ, setups: same } as unknown as ServerChoices;
    expect(needed({}, servers)).toEqual([
      ['/admin/settings/servers/setup', 'Server 1 · one is not ready.', true],
    ]);
  });

  it.each([
    ['is no longer saved', []],
    ['is being prepared', [{ ...setup('one'), pending: true }]],
    ['is used by elm', [{ ...setup('one'), servers: [{ id: 'a', name: 'elm' }] }]],
    ['', [{ ...setup('one'), servers: [{ id: 'a', name: 'elm' }], autoscaling: true }]],
  ])('knows why a chosen setup cannot be taken: %s', (why, setups) => {
    const servers = { ...READ, setups } as unknown as ServerChoices;
    const place = '/admin/settings/servers/setup';
    expect(needed({}, servers)).toEqual(why ? [[place, `one ${why}.`, true]] : []);
  });
});
