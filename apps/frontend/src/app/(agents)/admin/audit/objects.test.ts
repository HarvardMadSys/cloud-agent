import { describe, expect, it } from 'vitest';

import type { AdminAuditLogEntry } from '@/lib/api/admin';
import { auditEntry } from '@/test/adminOverview';

import { objectOf } from './objects';
import { recordNames } from './recordNames';

const NAMES = {
  records: recordNames(
    new Map([['compute-1', { name: 'hazel' }]]),
    [
      { id: 'conn-key', name: 'Lab key', provider_id: 'existing_ssh' },
      { id: 'conn-lab', name: 'Lab account', provider_id: 'cloudlab' },
    ],
    { gone: new Set(['1a933da9-gone']) },
  ),
  servers: new Map([
    ['compute-1', 'hazel'],
    ['allocation-1', 'hazel'],
    ['runner-b', 'runner-b'],
  ]),
};
const about = (target_type: string, target_id: string, over: Partial<AdminAuditLogEntry> = {}) =>
  objectOf(auditEntry(1, { target_type, target_id, ...over }), NAMES);

describe('what an entry is about', () => {
  it.each([
    ['host', 'compute-1', 'Server hazel', '/admin/servers/compute-1'],
    // Known to the pool, and to no provider.
    ['host', 'runner-b', 'Server runner-b', '/admin/servers/runner-b'],
    ['host', 'any', 'Any server', undefined],
    ['compute_server', 'allocation-1', 'Server hazel', '/admin/servers/allocation-1'],
    ['sandbox', 'asbx_1', 'Sandbox asbx_1', '/admin/sandboxes/asbx_1'],
    ['compute_connection', 'conn-key', 'SSH key Lab key', '/admin/settings/servers/ssh-keys'],
    [
      'compute_connection',
      'conn-lab',
      'Cloud account Lab account',
      '/admin/settings/servers/cloud-accounts',
    ],
    ['runtime', 'claude-code', 'Agent Claude Code', '/admin/agents'],
    ['broadcast', 'b1', 'Announcement b1', '/admin/users/announcements/b1'],
    ['setting', 'application', 'Settings of the service', undefined],
    ['account', 'all', 'Every account', undefined],
  ])('is %s %s: %s', (type, id, name, href) => {
    expect(about(type, id)).toEqual({ name, href });
  });

  it('has no page once it is gone', () => {
    expect(about('host', 'runner-z')).toEqual({ name: 'Server runner-z', href: undefined });
    // The entry still says which server the lease was of.
    const lease = { details: { host: 'compute-1' } };
    expect(about('compute_server', 'allocation-9', lease)).toEqual({
      name: 'Server hazel',
      href: undefined,
    });
    expect(about('compute_connection', '1a933da9-gone')).toEqual({
      name: 'Cloud account or SSH key …9-gone (removed)',
    });
  });

  it.each([
    ['admin_token', 'shared', 'Shared recovery token', 'Security', '/admin/security#admin-tokens'],
    ['compute_profile', 'p1', 'Server setup p1', 'Server setup', '/admin/settings/servers/setup'],
    ['model_source', 'm1', 'Model connection m1', 'Models', '/admin/models'],
    [
      'signup_domain',
      'a.edu',
      'Sign-up domain a.edu',
      'Sign-in settings',
      '/admin/settings/sign-in#accounts.signup_domains',
    ],
  ])('names the page of %s %s apart, since it may be gone', (type, id, name, page, href) => {
    expect(about(type, id)).toEqual({ name, page: { name: page, href } });
  });

  it('has the name that the entry recorded', () => {
    expect(about('admin_token', 'atk_01', { details: { name: 'nightly' } })?.name).toBe(
      'Admin token nightly',
    );
    expect(about('admin_token', 'atk_00000000abcdef', { details: null })?.name).toBe(
      'Admin token …abcdef',
    );
    const domain = { details: { domain: 'lab.example', wildcard: true } };
    expect(about('signup_domain', 'lab.example', domain)?.name).toBe(
      'Sign-up domain *.lab.example',
    );
  });
});
