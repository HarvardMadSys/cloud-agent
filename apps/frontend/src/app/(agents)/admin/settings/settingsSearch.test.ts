import { describe, expect, it } from 'vitest';

import type { HostSettingDefinition } from '@/lib/api/admin';
import type { AgentAdminSettings } from '@/lib/api/adminSettings';

import {
  buildSettingsSearchItems,
  searchSettingsItems,
  type SettingsSearchItem,
} from './settingsSearchIndex';
import { accountProviderSnapshot } from './settingsTestFixtures';
import { inactiveSettingGovernor } from './settingsVisibility';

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
      label: 'Web address',
      description: 'The address people open the app at.',
      category: 'Sign-in',
      kind: 'string',
      default: '',
      secret: false,
    },
    {
      key: 'trust_proxy_headers',
      label: 'Trust client addresses from the proxy',
      description: 'Record the address a reverse proxy forwards.',
      category: 'Security',
      kind: 'boolean',
      default: false,
      secret: false,
    },
    {
      key: 'runtime_registry_url',
      label: 'Package registry',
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
  guide: '',
};

function items(over: Partial<Parameters<typeof buildSettingsSearchItems>[0]> = {}) {
  return buildSettingsSearchItems({
    snapshot,
    hostDefinitions: [hostDefinition],
    runtimes: ['claude-code', 'future-agent'],
    archiveAvailable: true,
    isSettingVisible: () => true,
    ...over,
  });
}

describe('settings search', () => {
  it('searches merged and original application categories, related groups, and descriptions', () => {
    const catalog = items();
    const token = catalog.find((item) => item.applicationKey === 'control_signing_secret');
    expect(searchSettingsItems(catalog, 'security signing')).toEqual([token]);
    expect(searchSettingsItems(catalog, 'encryption keys credential requests')).toEqual([token]);
    expect(token).toMatchObject({
      tab: 'operations',
      targetId: 'application-setting-control_signing_secret',
      section: 'Operations · Signing and encryption keys · Advanced',
    });
    const address = catalog.find((item) => item.applicationKey === 'web_base_url');
    expect(searchSettingsItems(catalog, 'general sign in public addresses')).toEqual([address]);
    expect(address).toMatchObject({
      tab: 'general',
      section: 'General · Public addresses',
    });
    expect(searchSettingsItems(catalog, 'newly introduced')).toEqual([
      expect.objectContaining({
        applicationKey: 'future.setting',
        tab: 'future-category',
      }),
    ]);
  });

  it('says which results sit under a collapsed Advanced section, and finds them all by it', () => {
    const catalog = items();
    const advanced = searchSettingsItems(catalog, 'advanced');
    expect(advanced.map((item) => [item.id, item.section])).toEqual([
      ['application:control_signing_secret', 'Operations · Signing and encryption keys · Advanced'],
      ['application:trust_proxy_headers', 'Operations · Session security · Advanced'],
      ['host:terminal_max_sessions', 'Sandbox · Advanced'],
      ['archive:max_archive_bytes', 'Sandbox archives · Advanced'],
      ['archive:multipart_threshold_bytes', 'Sandbox archives · Advanced'],
      ['archive:multipart_part_bytes', 'Sandbox archives · Advanced'],
    ]);
    expect(advanced[1]).toMatchObject({
      tab: 'operations',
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
    expect(searchSettingsItems(catalog, 'idle timeout')).toEqual([sandboxIdle, terminalIdle]);
  });

  it('finds a setting by the name it had before, first of all', () => {
    const [app, host] = [snapshot.definitions[1], hostDefinition];
    const mentions = { ...app, key: 'other', description: `See Web app URL and ${host.label}.` };
    const catalog = items({
      snapshot: {
        ...snapshot,
        definitions: [mentions, { ...app, former_label: 'Web app URL' }],
      },
      hostDefinitions: [{ ...host, former_label: 'Open shells' }],
    });
    const found = (query: string) => searchSettingsItems(catalog, query).map((item) => item.id);
    expect(found('web app url')).toEqual(['application:web_base_url', 'application:other']);
    expect(found('app url')).toEqual(['application:web_base_url', 'application:other']);
    expect(found('Open shells')).toEqual(['host:terminal_max_sessions']);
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
    expect(searchSettingsItems(catalog, 'npm registry')).toEqual([
      expect.objectContaining({
        applicationKey: 'runtime_registry_url',
        tab: 'versions',
        section: 'Agent versions · Agent packages',
      }),
    ]);
    expect(searchSettingsItems(catalog, 'multipart_part_bytes uploaded')).toEqual([
      expect.objectContaining({ tab: 'sandbox', targetId: 'archive-setting-multipart_part_bytes' }),
    ]);
    expect(searchSettingsItems(catalog, 'cloudlab profile_name')).toEqual([
      expect.objectContaining({ tab: 'compute', targetId: 'cloudlab-setting-profile_name' }),
    ]);
    expect(
      searchSettingsItems(catalog, 'chameleon').map((item) => item.href ?? item.targetId),
    ).toEqual(['compute-setting-autoscaling', '/admin/settings/servers/cloud-accounts']);
  });

  it('still finds a setting by the names its one-line summary leaves to the guide', () => {
    const definition = (key: string, label: string, category: string, description: string) => ({
      key,
      label,
      description,
      guide: 'operations.md#admin-settings',
      category,
      kind: 'string' as const,
      default: '',
      secret: false,
    });
    const catalog = items({
      snapshot: {
        ...snapshot,
        definitions: [
          ...snapshot.definitions,
          definition(
            'pgadmin_url',
            'pgAdmin, private address',
            'Database tools',
            'Where the control plane reaches pgAdmin, http://pgadmin:5050 for the bundled service. Empty turns pgAdmin off.',
          ),
          definition(
            'database_backup_download',
            'Backup download',
            'Database tools',
            'Lets administrators download a full database backup from Admin → Database. Each download is audited.',
          ),
          definition(
            'alert_webhook_url',
            'Webhook',
            'Operations',
            'Where queue and server alerts are posted as JSON. Its host must resolve to public addresses only.',
          ),
          definition(
            'accounts.admin_emails',
            'Always administrators',
            'Accounts',
            'Comma-separated. An account whose proven email is listed becomes an administrator when it signs in.',
          ),
          definition(
            'sign_in_provider.token_url',
            'Token address',
            'Sign-in provider',
            "Where the control plane trades the provider's one-time code for an identity token. Called from the control plane only.",
          ),
        ],
      },
      isSettingVisible: () => true,
    });
    const found = (query: string) => searchSettingsItems(catalog, query).map((item) => item.id);
    expect(found('AGENT_PGADMIN_URL')).toEqual(['application:pgadmin_url']);
    expect(found('AGENT_PGADMIN_BOOTSTRAP_URL')).toEqual(['application:pgadmin_url']);
    expect(found('AGENT_EGRESS_PROTECTED_CIDRS')).toEqual(['application:alert_webhook_url']);
    expect(found('ADMIN_EMAILS')).toEqual(['application:accounts.admin_emails']);
    expect(found('pg_dump')).toEqual(['application:database_backup_download']);
    expect(found('PKCE')).toEqual(['application:sign_in_provider.token_url']);
    expect(found('workload identity')).toEqual(['archive:enabled', 'archive:aws_access_key_id']);
  });

  it('makes the Compute tab discoverable before loading and includes archive fields only when available', () => {
    const catalog = items({
      snapshot: null,
      hostDefinitions: [],
      runtimes: [],
      archiveAvailable: false,
    });
    expect(catalog).toHaveLength(11);
    expect(catalog.filter((item) => item.tab === 'compute')).toHaveLength(7);
    expect(searchSettingsItems(catalog, 'ADMIN_TOKEN')).toEqual([
      expect.objectContaining({ tab: 'admin-tokens', targetId: 'admin-tokens-setting-list' }),
    ]);
    expect(searchSettingsItems(catalog, 'authorized_keys')).toEqual([
      expect.objectContaining({ targetId: 'compute-setting-ssh-key' }),
      expect.objectContaining({ href: '/admin/settings/servers/ssh-keys' }),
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
  const build = (isSettingVisible: (key: string) => boolean) =>
    buildSettingsSearchItems({
      snapshot: accountProviderSnapshot({}),
      hostDefinitions: [],
      runtimes: [],
      archiveAvailable: false,
      isSettingVisible,
    });

  it('leaves out fields that do not apply to the saved providers', () => {
    const snapshot = accountProviderSnapshot({ 'accounts.sms_provider': 'tencent' });
    const read = (key: string) => String(snapshot.values[key] ?? '');
    const items = buildSettingsSearchItems({
      snapshot,
      hostDefinitions: [],
      runtimes: [],
      archiveAvailable: false,
      isSettingVisible: (key) => inactiveSettingGovernor(key, read) === null,
    });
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
    const items = build((key) => !key.startsWith('accounts.smtp_'));
    expect(keys(searchSettingsItems(items, 'smtp'))).toEqual(['accounts.email_provider']);
    expect(keys(searchSettingsItems(items, 'Region'))).toEqual(['accounts.tencent_ses_region']);
  });
});
