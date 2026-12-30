import { describe, expect, it } from 'vitest';

import type { HostSettingDefinition } from '@/lib/api/admin';

import { auditChanges, changeField, changeValue } from './changes';

const TIMEOUT: HostSettingDefinition = {
  key: 'agent_timeout_s',
  env: 'AGENT_TIMEOUT_S',
  label: 'Longest turn',
  description: '',
  unit: 'seconds',
  default: 3600,
  minimum: 60,
  maximum: 86400,
  scope: 'runner',
  guide: '',
};

describe('what a recorded change changed', () => {
  it('reads application settings, each key with its previous value', () => {
    expect(
      auditChanges({
        revision: 4,
        changes: {
          signup_mode: { previous: 'open', value: 'invite' },
          unchanged: { previous: 1, value: 1 },
        },
      }),
    ).toEqual([{ field: 'signup_mode', before: 'open', after: 'invite' }]);
  });

  it('says of a secret whether it was set, replaced or cleared', () => {
    expect(
      auditChanges({
        changes: {
          set: { secret: true, previous: false, value: true },
          replaced: { secret: true, previous: true, value: true },
          cleared: { secret: true, previous: true, value: false },
        },
      }),
    ).toEqual([
      { field: 'set', before: null, after: 'Set' },
      { field: 'replaced', before: 'Set', after: 'Replaced' },
      { field: 'cleared', before: 'Set', after: 'Cleared' },
    ]);
  });

  it('reads the secrets of earlier rows the same way', () => {
    expect(
      auditChanges({
        changes: {
          set: { previous: null, value: '[redacted]' },
          replaced: { previous: '[redacted]', value: '[redacted]' },
          cleared: { previous: '[redacted]', value: null },
          untouched: { previous: null, value: null },
        },
      }),
    ).toEqual([
      { field: 'set', before: null, after: 'Set' },
      { field: 'replaced', before: 'Set', after: 'Replaced' },
      { field: 'cleared', before: 'Set', after: 'Cleared' },
    ]);
  });

  it('reads values recorded without what they replaced, as pgAdmin setup once did', () => {
    expect(auditChanges({ revision: 2, changes: { pgadmin_url: 'http://pgadmin:5050' } })).toEqual([
      { field: 'pgadmin_url', before: undefined, after: 'http://pgadmin:5050' },
    ]);
  });

  it('reads the sandbox settings of earlier rows beside their old values', () => {
    expect(
      auditChanges({
        host: 'rtx6000b',
        changes: { agent_timeout_s: 7200, terminal_limit: null },
        old_values: { agent_timeout_s: 3600, terminal_limit: 4 },
      }),
    ).toEqual([
      { field: 'agent_timeout_s', before: 3600, after: 7200 },
      { field: 'terminal_limit', before: 4, after: null },
    ]);
  });

  it("reads an account's states, field by field", () => {
    expect(
      auditChanges({
        from: { status: 'active', admission: 'pending', is_admin: false },
        to: { status: 'active', admission: 'approved', is_admin: false },
        version: 3,
      }),
    ).toEqual([{ field: 'admission', before: 'pending', after: 'approved' }]);
    expect(auditChanges({ to: { status: 'active' } })).toEqual([
      { field: 'status', before: undefined, after: 'active' },
    ]);
  });

  it('reads old and new values, single or whole snapshots', () => {
    expect(
      auditChanges({
        runtime: 'codex',
        old_version: '0.40.0',
        new_version: null,
        old_revision: 2,
        new_revision: 3,
        old_settings: { enabled: false, region: 'us-east-1' },
        new_settings: { enabled: true, region: 'us-east-1' },
      }),
    ).toEqual([
      { field: 'version', before: '0.40.0', after: null },
      { field: 'revision', before: 2, after: 3 },
      { field: 'enabled', before: false, after: true },
    ]);
  });

  it('finds nothing in details that record no change', () => {
    expect(auditChanges(null)).toEqual([]);
    expect(auditChanges({ host: 'rtx6000b', old_slots: 4 })).toEqual([]);
    expect(auditChanges({ sandbox_id: 'asbx_1', request_id: 'r' })).toEqual([]);
  });
});

describe('a change as the page shows it', () => {
  it('names a sandbox setting as Settings does, and anything else by its key', () => {
    expect(changeField('agent_timeout_s', [TIMEOUT])).toBe('Longest turn');
    expect(changeField('admission', [TIMEOUT])).toBe('admission');
  });

  it('says which one, by its key, where two settings have one name', () => {
    const regions = ['email.region', 'sms.region'].map((key) => ({ key, label: 'Region' }));
    expect(changeField('sms.region', [TIMEOUT, ...regions])).toBe('Region (sms.region)');
  });

  it('shows each kind of value in words', () => {
    expect(changeValue(7200, 'agent_timeout_s', [TIMEOUT])).toBe('2 hours');
    expect(changeValue(7200, 'other', [TIMEOUT])).toBe('7200');
    const days = { key: 'days', label: 'Sign in again after', unit: 'days' };
    expect(changeValue(30, 'days', [days])).toBe('30 days');
    expect(changeValue(1, 'days', [days])).toBe('1 day');
    expect(changeValue(undefined, 'x', [])).toBe('Not recorded');
    expect(changeValue(null, 'x', [])).toBe('Not set');
    expect(changeValue('', 'x', [])).toBe('Not set');
    expect(changeValue(false, 'x', [])).toBe('Off');
    expect(changeValue(['a', 'b'], 'x', [])).toBe('["a","b"]');
  });
});
