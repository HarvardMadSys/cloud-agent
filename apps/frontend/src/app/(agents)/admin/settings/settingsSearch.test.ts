import { describe, expect, it } from 'vitest';

import type { HostSettingDefinition } from '@/lib/api/admin';
import type { AgentAdminSettings } from '@/lib/api/adminSettings';

import {
  buildSettingsSearchItems,
  searchSettingsItems,
  type SettingsSearchItem,
} from './settingsSearchIndex';
import { accountProviderSnapshot } from './settingsTestFixtures';

const snapshot: AgentAdminSettings = {
  revision: 1,
  definitions: [
    {
      key: 'control_signing_secret',
      label: 'Control signing secret',
      description: 'Credential used to sign control requests.',
      category: 'Security',
      kind: 'string',
      default: 'private-default-value',
      secret: true,
    },
    {
      key: 'web_base_url',
      label: 'Web app URL',
      description: 'The address people open the app at.',
      category: 'Sign-in',
      kind: 'string',
      default: '',
      secret: false,
    },
    {
      key: 'trust_proxy_headers',
      label: 'Trust forwarded client addresses',
      description: 'Record the address a reverse proxy forwards.',
      category: 'Security',
      kind: 'boolean',
      default: false,
      secret: false,
    },
    {
      key: 'runtime_registry_url',
      label: 'Agent package registry',
      description: 'The npm registry agent versions come from.',
      category: 'Agent versions',
      kind: 'string',
      default: '',
      secret: false,
    },
    {
      key: 'future.setting',
      label: 'Future limit',
      description: 'A newly introduced setting.',
      category: 'Future / category ✓',
      kind: 'integer',
      default: 10,
      secret: false,
    },
  ],
  values: { control_signing_secret: null, 'future.setting': 73129 },
  secret_configured: { control_signing_secret: true },
};

const hostDefinition: HostSettingDefinition = {
  key: 'terminal_max_sessions',
  env: 'AGENT_TERMINAL_MAX_SESSIONS',
  label: 'Terminal sessions',
  description: 'Maximum terminals opened in one sandbox.',
  unit: 'count',
  default: 77,
  minimum: 1,
  maximum: 100,
  scope: 'sandbox_manager',
};

function items(over: Partial<Parameters<typeof buildSettingsSearchItems>[0]> = {}) {
  return buildSettingsSearchItems({
    snapshot,
    hostDefinitions: [hostDefinition],
    runtimes: ['claude-code', 'future-agent'],
    archiveAvailable: true,
    ...over,
  });
}

describe('settings search', () => {
  it('searches merged and original application categories, related groups, and descriptions', () => {
    const catalog = items();
    const token = catalog.find((item) => item.applicationKey === 'control_signing_secret');
    expect(searchSettingsItems(catalog, 'security signing')).toEqual([token]);
    expect(searchSettingsItems(catalog, 'encryption keys credential requests')).toEqual([token]);
    // Security is no section of its own any more; its name still finds its
    // settings, its keys under Operations' Advanced.
    expect(token).toMatchObject({
      tab: 'application-Operations',
      targetId: 'application-setting-control_signing_secret',
      section: 'Operations · Advanced',
    });
    const address = catalog.find((item) => item.applicationKey === 'web_base_url');
    expect(searchSettingsItems(catalog, 'general sign in public addresses')).toEqual([address]);
    expect(address).toMatchObject({ tab: 'application-General', section: 'General' });
    // A new definition stays searchable, on the tab of its own new category.
    expect(searchSettingsItems(catalog, 'newly introduced')).toEqual([
      expect.objectContaining({
        applicationKey: 'future.setting',
        tab: 'application-Future%20%2F%20category%20%E2%9C%93',
      }),
    ]);
  });

  it('says which results sit under a collapsed Advanced section, and finds them all by it', () => {
    const catalog = items();
    const advanced = searchSettingsItems(catalog, 'advanced');
    expect(advanced.map((item) => [item.id, item.section])).toEqual([
      ['application:control_signing_secret', 'Operations · Advanced'],
      ['application:trust_proxy_headers', 'Operations · Advanced'],
      ['host:terminal_max_sessions', 'Sandbox · Advanced'],
      ['archive:max_archive_bytes', 'Sandbox archives · Advanced'],
      ['archive:multipart_threshold_bytes', 'Sandbox archives · Advanced'],
      ['archive:multipart_part_bytes', 'Sandbox archives · Advanced'],
    ]);
    // A result still opens the setting itself; the page expands its section.
    expect(advanced[1]).toMatchObject({
      tab: 'application-Operations',
      targetId: 'application-setting-trust_proxy_headers',
    });
    expect(catalog.find((item) => item.id === 'archive:s3_uri')?.section).toBe('Sandbox archives');
  });

  it('normalizes case, underscores, and punctuation and requires every query token', () => {
    const catalog = items();
    expect(searchSettingsItems(catalog, '  CONTROL_SIGNING.SECRET  ')).toEqual([
      catalog.find((item) => item.id === 'application:control_signing_secret'),
    ]);
    expect(searchSettingsItems(catalog, 'AGENT_TERMINAL_MAX_SESSIONS sandbox')).toEqual([
      catalog.find((item) => item.id === 'host:terminal_max_sessions'),
    ]);
    expect(searchSettingsItems(catalog, 'github unmatched-term')).toEqual([]);
    expect(searchSettingsItems(catalog, '   ')).toEqual([]);
    expect(searchSettingsItems(catalog, '__...--')).toEqual([]);
  });

  it('lists a setting the query names before ones that only mention it, as Enter opens the first', () => {
    const item = (id: string, label: string, description: string): SettingsSearchItem => ({
      id,
      label,
      description,
      section: 'Sandbox',
      tab: 'sandbox',
      targetId: id,
    });
    const sandboxIdle = item(
      'sandbox',
      'Sandbox idle timeout',
      'Stops it once no terminal is open.',
    );
    const terminalIdle = item('terminal', 'Terminal idle timeout', 'Closes a terminal left idle.');
    const plan = item(
      'plan',
      'Muse Code on owners’ plans',
      'Turning it off: see the release notes.',
    );
    const lease = item('lease', 'Turn lease', 'How long a server holds a turn.');
    const catalog = [sandboxIdle, terminalIdle, plan, lease];
    expect(searchSettingsItems(catalog, 'terminal idle')).toEqual([terminalIdle, sandboxIdle]);
    expect(searchSettingsItems(catalog, 'Turn lease')).toEqual([lease, plan]);
    // Equal matches keep the page's order.
    expect(searchSettingsItems(catalog, 'idle timeout')).toEqual([sandboxIdle, terminalIdle]);
  });

  it('routes host, agent version, archive, and Compute metadata to their controls', () => {
    const catalog = items();
    expect(searchSettingsItems(catalog, 'terminal_max_sessions')).toEqual([
      expect.objectContaining({ tab: 'sandbox', targetId: 'host-setting-terminal_max_sessions' }),
    ]);
    expect(searchSettingsItems(catalog, 'claude code')).toEqual([
      expect.objectContaining({ tab: 'versions', targetId: 'agent-version-claude-code' }),
    ]);
    expect(searchSettingsItems(catalog, 'future agent')).toEqual([
      expect.objectContaining({ tab: 'versions', targetId: 'agent-version-future-agent' }),
    ]);
    // The agent package registry is an application setting shown on Agent versions.
    expect(searchSettingsItems(catalog, 'npm registry')).toEqual([
      expect.objectContaining({
        applicationKey: 'runtime_registry_url',
        tab: 'versions',
        section: 'Agent versions',
      }),
    ]);
    expect(searchSettingsItems(catalog, 'multipart_part_bytes uploaded')).toEqual([
      expect.objectContaining({ tab: 'sandbox', targetId: 'archive-setting-multipart_part_bytes' }),
    ]);
    expect(searchSettingsItems(catalog, 'cloudlab profile_name')).toEqual([
      expect.objectContaining({ tab: 'compute', targetId: 'cloudlab-setting-profile_name' }),
    ]);
    // Every account is added on the Servers tab, so a provider's name finds where.
    expect(searchSettingsItems(catalog, 'chameleon').map((item) => item.targetId)).toEqual([
      'compute-setting-accounts',
      'compute-setting-autoscaling',
    ]);
  });

  it('makes the Compute tab discoverable before loading and includes archive fields only when available', () => {
    const catalog = items({
      snapshot: null,
      hostDefinitions: [],
      runtimes: [],
      archiveAvailable: false,
    });
    expect(catalog).toHaveLength(9);
    expect(catalog.every((item) => item.tab === 'compute')).toBe(true);
    // The one SSH key every server signs in with has its own section.
    expect(searchSettingsItems(catalog, 'authorized_keys')).toEqual([
      expect.objectContaining({ targetId: 'compute-setting-ssh-key' }),
    ]);
    expect(searchSettingsItems(catalog, 'aws secret')).toEqual([]);
    expect(new Set(items().map((item) => item.id)).size).toBe(items().length);
  });

  it('excludes saved values, defaults, and secret configuration from the catalog', () => {
    const catalog = items();
    for (const query of ['private-default-value', '73129', '77']) {
      expect(searchSettingsItems(catalog, query)).toEqual([]);
    }
    for (const item of catalog) {
      expect(item).not.toHaveProperty('value');
      expect(item).not.toHaveProperty('default');
      expect(item).not.toHaveProperty('secret_configured');
    }
    expect(JSON.stringify(catalog)).not.toContain('private-default-value');
  });
});

describe('provider-aware search items', () => {
  const keys = (items: { applicationKey?: string }[]) => items.map((item) => item.applicationKey);
  const build = (values = {}, isSettingVisible?: (key: string) => boolean) =>
    buildSettingsSearchItems({
      snapshot: accountProviderSnapshot(values),
      hostDefinitions: [],
      runtimes: [],
      archiveAvailable: false,
      isSettingVisible,
    });

  it('leaves out fields that do not apply to the saved providers', () => {
    const items = build({ 'accounts.sms_provider': 'tencent' });
    expect(keys(items)).toContain('accounts.smtp_host');
    for (const hidden of [
      'accounts.tencent_ses_region',
      'accounts.sms_provider',
      'accounts.tencent_sms_app_id',
      'accounts.tencent_secret_id',
    ]) {
      expect(keys(items)).not.toContain(hidden);
    }
    expect(keys(searchSettingsItems(items, 'tencent'))).toEqual([
      'accounts.email_provider',
      'accounts.sms_enabled',
    ]);
  });

  it('uses the caller’s visibility, which includes unsaved drafts', () => {
    const items = build({}, (key) => !key.startsWith('accounts.smtp_'));
    expect(keys(searchSettingsItems(items, 'smtp'))).toEqual(['accounts.email_provider']);
    expect(keys(searchSettingsItems(items, 'Tencent SES region'))).toEqual([
      'accounts.tencent_ses_region',
    ]);
  });
});
