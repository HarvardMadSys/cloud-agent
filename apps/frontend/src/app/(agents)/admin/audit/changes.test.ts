import { describe, expect, it } from 'vitest';

import type { HostSettingDefinition } from '@/lib/api/admin';

import { SETTINGS_PAGES } from '@/test/settings';

import { auditChanges, changeField, changeValue, type NamedSetting } from './changes';
import { recordNames, withSetups } from './recordNames';

/** Every setting of the pages, with the title of its group, as the page names them. */
const PUBLISHED: NamedSetting[] = SETTINGS_PAGES.flatMap(({ groups }) =>
  groups.flatMap(({ title: group, settings }) => settings.map((one) => ({ ...one, group }))),
);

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

  it('says in words which one it is where two settings of a document have one name', () => {
    const of = (document: string) => PUBLISHED.filter((one) => one.document === document);
    const said = (document: string, key: string) => changeField(key, of(document));
    expect(said('autoscaling', 'cloudlab.duration')).toBe('CloudLab lease length');
    expect(said('autoscaling', 'chameleon.node_types')).toBe('Chameleon node types, in order');
    expect(said('compute', 'cloudlab.ssh_username')).toBe('CloudLab SSH user');
    expect(said('compute', 'server_setup.control.username')).toBe('Control plane server SSH user');
    expect(said('application', 'mcp_request_timeout_s')).toBe('Request timeout, MCP connections');
    // The archive has one that others have too, in a document of its own.
    expect(changeField('region', of('sandbox-archive'), PUBLISHED)).toBe('Archive region');
    expect(changeField('bucket', of('sandbox-archive'), PUBLISHED)).toBe('Bucket');
    const all = PUBLISHED.map(({ document, key }) => [
      changeField(key, of(document!), PUBLISHED),
      key,
    ]);
    for (const [name, key] of all)
      expect(all.filter(([other, of]) => other === name && of !== key)).toEqual([]);
    for (const document of new Set(PUBLISHED.map((one) => one.document!))) {
      const names = of(document).map(({ key }) => said(document, key));
      expect(names.filter((name, at) => names.indexOf(name) !== at)).toEqual([]);
      expect(names.filter((name) => /[(_]/.test(name))).toEqual([]);
    }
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
  });

  it('shows a list as the review of a change does, recorded as a list or as the text of one', () => {
    const types = {
      key: 'node_types',
      label: 'Node types, in order',
      comma_separated: true,
      choices: [{ value: 'c6525', label: 'C6525' }],
    };
    expect(changeValue('c6525,d430', 'node_types', [types])).toBe('C6525, d430');
    expect(changeValue('', 'node_types', [types])).toBe('Not set');
    expect(changeValue(['a', 'b'], 'x', [])).toBe('a, b');
    expect(changeValue([], 'x', [])).toBe('Not set');
    const setups = { key: 'deployment_profiles', label: 'Server setups', unset: 'None' };
    const names = withSetups(recordNames(new Map(), []), [{ id: 'setup-1', label: 'Setup 1' }]);
    expect(changeValue(['setup-1', 'setup-2'], setups.key, [setups], names)).toBe(
      'Setup 1, setup-2',
    );
    expect(changeValue([], setups.key, [setups], names)).toBe('None');
    expect(changeValue('setup-1', 'reason', [], names)).toBe('setup-1');
    const twice = withSetups(recordNames(new Map(), []), [
      { id: 'auto-1a', label: 'Server 1' },
      { id: 'auto-2b', label: 'Server 2' },
      { id: 'auto-3c', label: 'Server 1' },
    ]);
    expect(changeValue(['auto-1a', 'auto-2b', 'auto-3c'], setups.key, [setups], twice)).toBe(
      'Server 1 · auto-1a, Server 2, Server 1 · auto-3c',
    );
  });
});
