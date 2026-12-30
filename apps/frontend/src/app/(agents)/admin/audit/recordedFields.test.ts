import { describe, expect, it } from 'vitest';

import type { SettingField } from '@/components/features/admin/values/types';
import type { AdminAuditLogEntry } from '@/lib/api/admin';
import { accountAdminEn } from '@/lib/i18n/dictionaries/accountAdmin';
import { auditEntry } from '@/test/adminOverview';
import { SERVER_SETTINGS, SETTINGS_PAGES } from '@/test/settings';

import { settingsOfOneServer } from '../reads/settings';
import { recordedInWords } from '../settings/recorded';
import { changeValue, type NamedSetting } from './changes';
import { recordedChanges } from './describe';

const ON_PAGES: NamedSetting[] = SETTINGS_PAGES.flatMap(({ groups }) =>
  groups.flatMap(({ settings }) => settings),
);
const PUBLISHED = [...ON_PAGES, ...settingsOfOneServer(SERVER_SETTINGS)];
const changed = (over: Partial<AdminAuditLogEntry>) =>
  recordedChanges(auditEntry(1, over), PUBLISHED).map(({ field, before, after }) => [
    field,
    before,
    after,
  ]);

describe('what the fields of an entry are called', () => {
  it('has the words of Users for what an account may do', () => {
    const word = (key: string) => accountAdminEn[`adminAccounts.${key}` as keyof object];
    const states = (from: object, to: object) => changed({ details: { from, to } });
    for (const [admission, key] of [
      ['approved', 'count.approved'],
      ['rejected', 'filter.rejected'],
      ['revoked', 'count.withdrawn'],
      ['not_applied', 'filter.notApplied'],
    ])
      expect(states({ admission: 'pending' }, { admission })).toEqual([
        [word('column.access'), word('count.waiting'), word(key)],
      ]);
    for (const status of ['suspended', 'deleted'])
      expect(states({ status: 'active' }, { status })).toEqual([
        [word('column.account'), word('state.active'), word(`state.${status}`)],
      ]);
    expect(states({ is_admin: false }, { is_admin: true })).toEqual([
      ['Administrator', 'No', 'Yes'],
    ]);
    expect(states({ running_turns: 11 }, { running_turns: 'default' })).toEqual([
      ['Running turns', '11', 'Default'],
    ]);
  });

  it.each([
    ['compute_server', 'allocation-1', 'Renew automatically'],
    ['setting', 'cloudlab_autoscaling', 'Auto-scaling'],
    ['setting', 'sandbox_archive', 'Archive to S3'],
  ])('is by the document that they are of: enabled of %s %s', (target_type, target_id, name) => {
    const details = { changes: { enabled: { previous: false, value: true } } };
    expect(changed({ target_type, target_id, details })).toEqual([[name, 'Off', 'On']]);
  });

  it('has the word of Settings for a value that nobody entered', () => {
    const differing = ON_PAGES.flatMap((setting) => {
      const field = setting as unknown as SettingField;
      const words = [null, ...(field.default === '' ? [''] : [])].map((value) => [
        changeValue(value, field.key, [setting]),
        recordedInWords(field, value),
      ]);
      return words.some(([log, settings]) => log !== settings) ? [field.key] : [];
    });
    // Settings has the choices of this one from the servers that there are.
    expect(differing).toEqual(['active_host']);
  });

  it('says that a version or a number of turns went back to its default', () => {
    const back = (over: Partial<AdminAuditLogEntry>) => changed(over)[0].slice(1);
    const version = { old_version: '0.47.0', new_version: null };
    expect(
      back({ action: 'agent.runtime_version.set', target_type: 'runtime', details: version }),
    ).toEqual(['0.47.0', 'Default']);
    const slots = { changes: { slots: { previous: null, value: 8 } } };
    expect(
      back({ action: 'agent.runner_host.set_slots', target_type: 'host', details: slots }),
    ).toEqual(['The number from its installation', '8']);
  });

  it('has words for what is no longer a setting', () => {
    const changes = {
      'cloudlab.host_key_source': { previous: 'known_hosts', value: 'registration' },
    };
    expect(changed({ target_type: 'setting', target_id: 'compute', details: { changes } })).toEqual(
      [
        [
          'CloudLab SSH host-key checking',
          'Verified keys saved on the SSH key',
          'Registered by the node at first boot',
        ],
      ],
    );
  });

  it('has the units and choices of a lease', () => {
    const changes = {
      management_mode: { previous: 'observe', value: 'manage' },
      extend_to_horizon_seconds: { previous: 14_400, value: 28_800 },
      move_out_before_seconds: { previous: 3600, value: 0 },
    };
    expect(
      changed({ target_type: 'compute_server', target_id: 'allocation-1', details: { changes } }),
    ).toEqual([
      ['This deployment', 'Watches the lease', 'Manages the lease'],
      ['Extend by', '4 hours', '8 hours'],
      ['Move sandboxes before the end', '1 hour', 'Never'],
    ]);
  });
});
