import { vi } from 'vitest';

import type { HostSettingDefinition } from '@/lib/api/admin';
import type { SandboxArchiveSettings } from '@/lib/api/adminArchiveSettings';
import type { AgentAdminSettings } from '@/lib/api/adminSettings';
import type { RuntimeUpgradeItem, RuntimeUpgrades } from '@/lib/api/adminRuntimeUpgrades';

export function applicationSnapshot(over: Partial<AgentAdminSettings> = {}): AgentAdminSettings {
  return {
    revision: 1,
    definitions: [
      {
        key: 'site.app_name',
        label: 'Application name',
        description: 'Name shown in the application.',
        category: 'Appearance',
        kind: 'string',
        default: 'Cloud Agent',
        secret: false,
      },
      {
        key: 'identity.registration_enabled',
        label: 'Registration enabled',
        description: 'Allow new users to register.',
        category: 'Accounts',
        kind: 'boolean',
        default: true,
        secret: false,
      },
      {
        key: 'future.maximum',
        label: 'Future limit',
        description: 'A setting introduced by the server.',
        category: 'Future / category ✓',
        kind: 'integer',
        default: 10,
        minimum: 1,
        maximum: 100,
        secret: false,
      },
    ],
    values: {
      'site.app_name': 'Cloud Agent',
      'identity.registration_enabled': true,
      'future.maximum': 10,
    },
    secret_configured: {},
    ...over,
  };
}

type AccountField = [
  key: string,
  label: string,
  kind: 'string' | 'boolean' | 'integer',
  value: string | number | boolean,
  extra?: { secret?: true; choices?: string[]; sent_to?: string[] },
];

// A slice of the server's account registry; labels match it.
const ACCOUNT_FIELDS: AccountField[] = [
  ['accounts.signup_enabled', 'Open sign-up', 'boolean', true],
  [
    'accounts.email_provider',
    'Email provider',
    'string',
    'smtp',
    { choices: ['smtp', 'tencent_ses'] },
  ],
  ['accounts.smtp_host', 'SMTP host', 'string', ''],
  [
    'accounts.smtp_password',
    'SMTP password',
    'string',
    '',
    { secret: true, sent_to: ['accounts.smtp_host'] },
  ],
  ['accounts.smtp_from', 'Sender address', 'string', ''],
  [
    'accounts.tencent_ses_region',
    'Tencent SES region',
    'string',
    'ap-guangzhou',
    { choices: ['ap-guangzhou', 'ap-hongkong'] },
  ],
  ['accounts.tencent_ses_from_email', 'Tencent SES sender address', 'string', ''],
  [
    'accounts.tencent_ses_template_verification',
    'Tencent SES verification template ID',
    'integer',
    0,
  ],
  ['accounts.sms_enabled', 'Phone sign-in', 'boolean', false],
  [
    'accounts.sms_provider',
    'Text message provider',
    'string',
    'none',
    { choices: ['none', 'tencent'] },
  ],
  ['accounts.sms_code_ttl_s', 'Code lifetime (seconds)', 'integer', 300],
  ['accounts.tencent_secret_id', 'Tencent Cloud SecretId', 'string', '', { secret: true }],
  ['accounts.tencent_secret_key', 'Tencent Cloud SecretKey', 'string', '', { secret: true }],
  ['accounts.tencent_sms_app_id', 'Tencent SMS application ID', 'string', ''],
  ['accounts.tencent_sms_template_id', 'Tencent SMS template ID', 'string', ''],
  ['accounts.turnstile_site_key', 'Turnstile site key', 'string', ''],
];

/** The account settings with `values` saved over the registry defaults. */
export function accountProviderSnapshot(
  values: Record<string, string | number | boolean> = {},
  over: Partial<AgentAdminSettings> = {},
): AgentAdminSettings {
  return {
    revision: 1,
    definitions: ACCOUNT_FIELDS.map(([key, label, kind, value, extra = {}]) => ({
      key,
      label,
      description: '',
      category: 'Accounts',
      kind,
      default: value,
      secret: !!extra.secret,
      ...(extra.choices ? { choices: extra.choices } : {}),
      ...(extra.sent_to ? { sent_to: extra.sent_to } : {}),
    })),
    values: {
      ...Object.fromEntries(
        ACCOUNT_FIELDS.map(([key, , , value, extra]) => [key, extra?.secret ? null : value]),
      ),
      ...values,
    },
    secret_configured: Object.fromEntries(
      ACCOUNT_FIELDS.filter(([, , , , extra]) => extra?.secret).map(([key]) => [key, false]),
    ),
    ...over,
  };
}

export function upgrades(runtimes: RuntimeUpgradeItem[]): RuntimeUpgrades {
  return { runtimes, registry_waiting_on: [] };
}

/** An npm agent that nothing has been reported for. */
export function runtimeUpgrade(over: Partial<RuntimeUpgradeItem> = {}): RuntimeUpgradeItem {
  return {
    runtime: 'codex',
    current_version: null,
    default_version: null,
    latest_version: null,
    latest_error: null,
    update_available: false,
    upgrade: null,
    source: 'npm',
    publisher: null,
    ...over,
  };
}

type UpgradeProgress = NonNullable<RuntimeUpgradeItem['upgrade']>;

/** An update that is downloading, unless `over` says otherwise. */
export function upgradeProgress(
  over: Partial<UpgradeProgress> & Pick<UpgradeProgress, 'version'>,
): UpgradeProgress {
  return {
    state: 'downloading',
    progress: 0,
    error: null,
    previous_version: null,
    activated_at: null,
    requested_at: null,
    kind: 'update',
    ...over,
  };
}

export function sandboxArchiveSettings(
  over: Partial<SandboxArchiveSettings> = {},
): SandboxArchiveSettings {
  return {
    enabled: false,
    s3_uri: 's3://archive-bucket/cloud-agent/sandbox',
    region: 'us-east-1',
    kms_key_arn: 'arn:aws:kms:us-east-1:123456789012:key/00000000-0000-0000-0000-000000000000',
    expected_bucket_owner: '123456789012',
    aws_access_key_id: '',
    aws_secret_access_key_configured: false,
    max_archive_bytes: 2_147_483_648,
    multipart_threshold_bytes: 8_388_608,
    multipart_part_bytes: 8_388_608,
    revision: 1,
    updated_at: null,
    checkpoints_enabled: false,
    ...over,
  };
}

/** Every read is left unanswered until a test answers it. */
export function computeApiMock() {
  const unanswered = () => vi.fn(() => new Promise<never>(() => {}));
  return {
    getCloudLabDefaults: unanswered(),
    saveCloudLabDefaults: vi.fn(),
    getChameleonDefaults: unanswered(),
    saveChameleonDefaults: vi.fn(),
    getComputeProviders: unanswered(),
    getComputeConnections: unanswered(),
    getComputeServers: unanswered(),
    getComputeAutomaticSetup: unanswered(),
  };
}

export function tokensMock() {
  return {
    listAdminTokens: vi.fn(async () => ({
      tokens: [],
      default_expiry_days: 90,
      max_expiry_days: 365,
    })),
    createAdminToken: vi.fn(),
    revokeAdminToken: vi.fn(),
  };
}

export const hostSettingDefinitions: HostSettingDefinition[] = [
  {
    key: 'agent_timeout_s',
    env: 'AGENT_TIMEOUT_S',
    label: 'Turn time limit',
    description: 'How long one agent turn may run before the host stops it.',
    unit: 'seconds',
    default: 3600,
    minimum: 60,
    maximum: 86400,
    scope: 'runner',
    guide: '',
  },
  {
    key: 'source_import_max_mib',
    env: 'AGENT_SOURCE_IMPORT_MAX_MIB',
    label: 'Repository size limit',
    description: 'Maximum checkout size.',
    unit: 'MiB',
    default: 1024,
    minimum: 1,
    maximum: 65536,
    scope: 'runner',
    guide: '',
  },
  {
    key: 'chat_idle_timeout_s',
    env: 'AGENT_CHAT_IDLE_TIMEOUT_S',
    label: 'Sandbox idle timeout',
    description: 'When an idle sandbox stops.',
    unit: 'seconds',
    default: 1800,
    minimum: 60,
    maximum: 604800,
    scope: 'both',
    guide: '',
  },
  {
    key: 'shared_resident_capacity',
    env: 'AGENT_SHARED_RESIDENT_CAPACITY',
    label: 'Sessions per sandbox',
    description: 'Capacity of a new sandbox. Existing sandboxes keep theirs.',
    unit: 'count',
    default: 8,
    minimum: 2,
    maximum: 128,
    scope: 'runner',
    guide: '',
  },
  {
    key: 'terminal_idle_ttl_s',
    env: 'AGENT_TERMINAL_IDLE_TTL_SECONDS',
    label: 'Terminal idle timeout',
    description: 'When an idle terminal closes.',
    unit: 'seconds',
    default: 1800,
    minimum: 60,
    maximum: 86400,
    scope: 'sandbox_manager',
    guide: '',
  },
  {
    key: 'terminal_hard_ttl_s',
    env: 'AGENT_TERMINAL_HARD_TTL_SECONDS',
    label: 'Terminal max lifetime',
    description: 'Maximum terminal lifetime.',
    unit: 'seconds',
    default: 28800,
    minimum: 60,
    maximum: 86400,
    scope: 'sandbox_manager',
    guide: '',
  },
  {
    key: 'terminal_max_sessions',
    env: 'AGENT_TERMINAL_MAX_SESSIONS',
    label: 'Terminals per server',
    description: 'How many interactive terminals one server may hold open at once.',
    unit: 'count',
    default: 64,
    minimum: 1,
    maximum: 4096,
    scope: 'sandbox_manager',
    guide: '',
  },
];

export const resourceDefinitions: HostSettingDefinition[] = [
  {
    key: 'sandbox_cpu_millicores',
    env: 'AGENT_SANDBOX_CPU_MILLICORES',
    label: 'Container CPU',
    description: 'CPU limit for new sandboxes. Existing sandboxes keep their limit.',
    unit: 'millicores',
    default: 2000,
    minimum: 100,
    maximum: 256000,
    scope: 'runner',
    guide: '',
  },
  {
    key: 'sandbox_memory_mib',
    env: 'AGENT_SANDBOX_MEMORY_MIB',
    label: 'Container memory',
    description: 'Memory limit for new sandboxes. Existing sandboxes keep their limit.',
    unit: 'MiB',
    default: 4096,
    minimum: 128,
    maximum: 1048576,
    scope: 'runner',
    guide: '',
  },
  {
    key: 'sandbox_disk_mib',
    env: 'AGENT_SANDBOX_DISK_MIB',
    label: 'Container disk',
    description: 'Disk quota for new sandboxes. Zero disables the per-container quota.',
    unit: 'MiB',
    default: 0,
    minimum: 0,
    maximum: 16777216,
    scope: 'runner',
    guide: '',
  },
];
