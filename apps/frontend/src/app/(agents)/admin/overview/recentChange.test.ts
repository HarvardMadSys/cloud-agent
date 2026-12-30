import { describe, expect, it } from 'vitest';

import type { AdminAuditLogEntry } from '@/lib/api/admin';
import { auditEntry } from '@/test/adminOverview';

import { recordNames } from '../audit/recordNames';
import { recentChange } from './recentChange';

const NAMES = {
  definitions: [
    { key: 'sandbox_memory_mib', label: 'Memory', unit: 'MiB' },
    { key: 'accounts.signup_enabled', label: 'Public sign-up' },
    { key: 'compute.max_servers', label: 'Most servers' },
  ],
  records: recordNames(new Map([['compute-1', { name: 'hazel', allocationId: 'a-1' }]]), [
    { id: 'conn-key', name: 'Lab key', provider_id: 'existing_ssh' },
  ]),
};

const OF_SERVICE = { target_type: 'setting', target_id: 'application', target_user_id: null };
const said = (over: Partial<AdminAuditLogEntry>) => {
  const { text, detail } = recentChange(auditEntry(1, { ...OF_SERVICE, ...over }), NAMES);
  return [text, detail];
};

describe('a recent change', () => {
  it('is named by the setting it changed, with the value before and after', () => {
    expect(
      said({
        action: 'agent.settings.update',
        details: {
          revision: 4,
          changes: { 'accounts.signup_enabled': { previous: false, value: true } },
        },
      }),
    ).toEqual(['Changed Public sign-up', 'Off → On']);
    expect(
      said({
        action: 'agent.settings.update',
        details: {
          changes: {
            'compute.max_servers': { previous: 4, value: 6 },
            'mail.sender_name': { previous: '', value: 'Lab' },
          },
        },
      }),
    ).toEqual(['Changed 2 settings', 'Most servers: 4 → 6 and 1 more']);
  });

  it('says which sign-up domains were added and removed', () => {
    expect(
      said({
        action: 'agent.settings.update',
        details: {
          changes: {
            'accounts.signup_domains': {
              previous: 'a.edu',
              value: 'a.edu, lab.edu',
              added: ['lab.edu'],
              removed: [],
            },
          },
        },
      })[1],
    ).toBe('Added lab.edu');
  });

  it('says the unit of an amount, and which setting where two have one name', () => {
    const definitions = [
      { key: 'accounts.tencent_ses_region', label: 'Region' },
      { key: 'accounts.tencent_sms_region', label: 'Region' },
      { key: 'accounts.session_ttl_days', label: 'Sign in again after', unit: 'days' },
    ];
    const changed = (key: string, previous: unknown, value: unknown) =>
      recentChange(
        auditEntry(1, {
          ...OF_SERVICE,
          action: 'agent.settings.update',
          details: { changes: { [key]: { previous, value } } },
        }),
        { ...NAMES, definitions },
      );
    expect(changed('accounts.tencent_sms_region', 'us-east-1', 'us-west-2').text).toBe(
      'Changed Tencent SMS region',
    );
    expect(changed('accounts.session_ttl_days', 30, 1).detail).toBe('30 days → 1 day');
  });

  it('reads the older shape of a server setting, and names the server', () => {
    const details = {
      changes: { sandbox_memory_mib: 8192 },
      old_values: { sandbox_memory_mib: 4096 },
    };
    expect(
      said({ action: 'agent.host_settings.set', target_id: 'host_defaults', details }),
    ).toEqual(['Changed Memory', 'All servers · 4 GiB → 8 GiB']);
    expect(
      said({
        action: 'agent.runner_host.set_settings',
        target_type: 'host',
        target_id: 'compute-1',
        details: { ...details, host: 'compute-1' },
      }),
    ).toEqual(['Changed Memory', 'hazel · 4 GiB → 8 GiB']);
  });

  it('says what was done and to what where no value was recorded', () => {
    expect(said({ action: 'agent.runner_host.drain', details: { host: 'compute-1' } })).toEqual([
      'Paused new work on hazel',
      null,
    ]);
    expect(said({ action: 'agent.settings.update', details: { revision: 4 } })).toEqual([
      'Changed application settings',
      null,
    ]);
    expect(
      said({ action: 'agent.compute.allocation.retire', target_label: 'elm', details: {} }),
    ).toEqual(['Requested releasing a server', 'elm']);
    expect(
      said({ action: 'agent.compute.autoscaling.retry', details: { failed_servers: 3 } }),
    ).toEqual(['Let auto-scaling try again after failed servers', null]);
  });

  it('names an SSH key, which the log has only the ID of', () => {
    expect(
      said({
        action: 'agent.compute.ssh_key.set',
        details: { changes: { ssh_connection_id: { previous: null, value: 'conn-key' } } },
      }),
    ).toEqual(['Changed the SSH key new servers sign in with', 'SSH key: Not set → Lab key']);
    expect(
      said({
        action: 'agent.compute.connection.create',
        target_type: 'compute_connection',
        target_id: 'conn-key',
        details: { connection_id: 'conn-key' },
      }),
    ).toEqual(['Added the SSH key Lab key', null]);
  });

  it('does not repeat a value that its sentence has, nor the number of a revision', () => {
    expect(
      said({
        action: 'agent.runtime_version.set',
        details: { runtime: 'codex', old_version: '1.0', new_version: '1.1' },
      })[1],
    ).toBeNull();
    expect(
      said({
        action: 'agent.sandbox_archive_settings.set',
        details: {
          old_revision: 1,
          new_revision: 2,
          old_settings: { enabled: true, region: 'a' },
          new_settings: { enabled: true, region: 'b' },
        },
      }),
    ).toEqual(['Changed sandbox archive settings', 'region: a → b']);
  });
});
