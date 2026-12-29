import type { HostSettingDefinition } from '@/lib/api/admin';
import type { AgentAdminSettings } from '@/lib/api/adminSettings';
import type { Translator } from '@/lib/i18n/translate';

import { agentName } from '../agents/agentNames';
import { isAdvancedHostSetting } from '../hosts/HostSettings';
import { CLOUD_ACCOUNTS, SERVER_SETUP, SSH_KEYS } from './servers/addresses';
import {
  HOSTED_CATEGORIES,
  applicationCategory,
  applicationCategoryTab,
  applicationSettingGroup,
  isAdvancedSetting,
} from './settingsOrganization';
import { GOVERNING_SEARCH_KEYWORDS } from './settingsVisibility';

/** Where a result leads: a setting of a tab, or another page of the console. */
type SearchPlace =
  | { tab: string; targetId: string; applicationKey?: string; href?: undefined }
  | { href: string; tab?: undefined; targetId?: undefined; applicationKey?: undefined };

export type SettingsSearchItem = SearchPlace & {
  id: string;
  label: string;
  /** The name it had before, which finds it as the present one does. */
  formerLabel?: string;
  description: string;
  section: string;
  /** Its name as a search result, for an item whose words follow the interface's language. */
  opens?: string;
  keywords?: string[];
  lang?: string;
};

interface StaticSearchField {
  key: string;
  label: string;
  description: string;
  keywords?: string[];
  advanced?: true;
}

/**
 * Names an administrator may search for that only the setting's guide gives: environment variables,
 * protocol fields and headers, tools and addresses.
 */
const APPLICATION_SEARCH_KEYWORDS: ReadonlyMap<string, string[]> = new Map([
  ['alert_webhook_url', ['AGENT_EGRESS_PROTECTED_CIDRS']],
  ['pgadmin_url', ['AGENT_PGADMIN_URL', 'AGENT_PGADMIN_BOOTSTRAP_URL']],
  ['database_backup_download', ['pg_dump']],
  ['accounts.require_email_verification', ['SMTP']],
  ['streams.max_per_user', ['Retry-After']],
  ['runtime_registry_url', ['registry.npmjs.org']],
  ['github_coauthor', ['users.noreply.github.com']],
  ['model_sign_in.authorize_url', ['code_challenge', 'S256']],
  ['model_sign_in.key_url', ['PKCE', 'code_verifier']],
  ['model_sign_in.secret', ['X-Application-Secret']],
  ['sign_in_provider.authorize_url', ['client_id', 'redirect_uri', 'code_challenge', 'S256']],
  [
    'sign_in_provider.token_url',
    ['PKCE', 'client_id', 'redirect_uri', 'code_verifier', 'access_token'],
  ],
  ['sign_in_provider.jwks_url', ['RS256']],
]);

/** Naming Advanced also lets a search for "advanced" list every such setting. */
function sectionName(section: string, advanced: boolean): string {
  return advanced ? `${section} · Advanced` : section;
}

const COMPUTE_FIELDS: StaticSearchField[] = [
  {
    key: 'ssh-key',
    label: 'SSH key',
    description: 'The one key every server and this node sign in with.',
    keywords: ['ssh key', 'public key', 'sign-in key', 'authorized_keys'],
  },
  {
    key: 'autoscaling',
    label: 'Auto-scaling',
    description: 'Grow and shrink a pool of cloud servers with demand.',
    keywords: ['autoscaling', 'pool', 'CloudLab', 'Chameleon'],
  },
];

/** The pages of their own that the Compute tab leads to. */
const SERVER_PAGES: SettingsSearchItem[] = [
  {
    id: 'servers:cloud-accounts',
    label: 'Cloud accounts',
    description: 'Add, check, edit or remove the accounts that servers are leased with.',
    section: 'Compute',
    href: CLOUD_ACCOUNTS,
    keywords: [
      'CloudLab',
      'Chameleon',
      'account',
      'credential',
      'application credential',
      'API token',
    ],
  },
  {
    id: 'servers:ssh-keys',
    label: 'SSH keys',
    description: 'Create, add, check, edit or remove the keys that servers accept.',
    section: 'Compute',
    href: SSH_KEYS,
    keywords: ['SSH key', 'public key', 'host keys', 'authorized_keys', 'fingerprint'],
  },
  {
    id: 'servers:setup',
    label: 'Server setup',
    description: 'Prepare the environment and the tunnel credentials that new servers get.',
    section: 'Compute',
    href: SERVER_SETUP,
    keywords: [
      'automatic setup',
      'manual setup',
      'tunnel',
      'control plane',
      'this node',
      'ssh',
      'sandbox networks',
      'DNS server',
      'blocked networks',
    ],
  },
];

const ADMIN_TOKEN_FIELDS: StaticSearchField[] = [
  {
    key: 'list',
    label: 'Admin tokens',
    description: 'Create and revoke the named tokens automation calls the admin API with.',
    keywords: ['admin token', 'API token', 'automation', 'ADMIN_TOKEN', 'recovery', 'revoke'],
  },
];

const CLOUDLAB_FIELDS: StaticSearchField[] = [
  {
    key: 'project',
    label: 'CloudLab project',
    description: 'Project that will own new experiments.',
  },
  {
    key: 'duration',
    label: 'Initial duration (hours)',
    description: 'Choose the project and initial lifetime for new CloudLab servers.',
    keywords: ['lifetime'],
  },
  {
    key: 'profile_project',
    label: 'Template project',
    description: 'Project that publishes the CloudLab profile.',
  },
  {
    key: 'profile_name',
    label: 'Template name',
    description: 'Name of the CloudLab profile to use.',
  },
  {
    key: 'ssh_username',
    label: 'CloudLab SSH user',
    description:
      'Customize the machine template, and the user new servers are signed in as with the SSH key in Settings → Compute.',
  },
];

const ARCHIVE_FIELDS: StaticSearchField[] = [
  {
    key: 'enabled',
    label: 'Enable sandbox archives',
    description:
      'Keeps an initial and a final copy of each sandbox in S3. While off, a deleted chat’s sandbox is removed without one.',
    keywords: ['access key', 'workload identity', 'KMS', 'versioning'],
  },
  {
    key: 'checkpoints',
    label: 'Save restorable checkpoints',
    description:
      'On by default with archives. At each clean stop, also store the container’s changes over its image, so another server can restore the chat once this one is removed.',
    keywords: ['checkpoint', 'restore', 'migration'],
  },
  {
    key: 's3_uri',
    label: 'S3 bucket',
    description:
      'Archives go to s3://<bucket>/cloud-agent/sandbox. Choose the bucket once: it cannot be changed after the first checkpoint or environment snapshot is stored there, and moving a deployment to another bucket is not supported.',
    keywords: ['destination', 's3'],
  },
  {
    key: 'region',
    label: 'AWS region',
    description: 'Enable archives and configure their destination, ownership, and encryption.',
  },
  {
    key: 'aws_access_key_id',
    label: 'AWS access key ID',
    description:
      'Optional. Without one, the control plane uses its own workload identity, which needs the bucket owner and KMS key.',
  },
  {
    key: 'aws_secret_access_key',
    label: 'AWS secret access key',
    description: 'Write-only. It is not shown again after saving.',
  },
  {
    key: 'expected_bucket_owner',
    label: 'Expected bucket owner',
    description: 'Enable archives and configure their destination, ownership, and encryption.',
  },
  {
    key: 'kms_key_arn',
    label: 'Customer-managed KMS key ARN',
    description: 'Enable archives and configure their destination, ownership, and encryption.',
  },
  {
    key: 'max_archive_bytes',
    label: 'Maximum archive bytes',
    description: 'Maximum compressed size of one archive. Hard limit: 4 GiB.',
    advanced: true,
  },
  {
    key: 'multipart_threshold_bytes',
    label: 'Multipart threshold bytes',
    description: 'Archives at or above this size use multipart upload. Maximum: 64 MiB.',
    advanced: true,
  },
  {
    key: 'multipart_part_bytes',
    label: 'Multipart part bytes',
    description: 'Size of each uploaded part, from 5 MiB through 64 MiB.',
    advanced: true,
  },
];

function staticItems(
  fields: StaticSearchField[],
  prefix: string,
  section: string,
  tab: string,
): SettingsSearchItem[] {
  return fields.map(({ key, label, description, keywords = [], advanced = false }) => ({
    id: `${prefix}:${key}`,
    label,
    description,
    section: sectionName(section, advanced),
    tab,
    targetId: `${prefix}-setting-${key}`,
    keywords: [key, ...keywords],
  }));
}

export function buildSettingsSearchItems({
  snapshot,
  hostDefinitions,
  runtimes,
  archiveAvailable,
  isSettingVisible,
}: {
  snapshot: AgentAdminSettings | null;
  hostDefinitions: HostSettingDefinition[];
  runtimes: string[];
  archiveAvailable: boolean;
  /** Whether an application setting applies now (with unsaved drafts); others are not offered. */
  isSettingVisible: (key: string) => boolean;
}): SettingsSearchItem[] {
  return [
    ...(snapshot?.definitions ?? []).flatMap((definition) => {
      if (!isSettingVisible(definition.key)) return [];
      const category = applicationCategory(definition);
      const tab = applicationCategoryTab(category);
      const section = HOSTED_CATEGORIES.get(category)?.section ?? category;
      const group = applicationSettingGroup(definition);
      return {
        id: `application:${definition.key}`,
        label: definition.label,
        formerLabel: definition.former_label,
        description: definition.description,
        section: sectionName(
          group === section ? section : `${section} · ${group}`,
          isAdvancedSetting(definition),
        ),
        tab,
        targetId: `application-setting-${definition.key}`,
        applicationKey: definition.key,
        keywords: [
          definition.key,
          definition.category,
          ...(GOVERNING_SEARCH_KEYWORDS.get(definition.key) ?? []),
          ...(APPLICATION_SEARCH_KEYWORDS.get(definition.key) ?? []),
        ],
      };
    }),
    ...hostDefinitions.map((definition) => ({
      id: `host:${definition.key}`,
      label: definition.label,
      formerLabel: definition.former_label ?? undefined,
      description: definition.description,
      section: sectionName('Sandbox', isAdvancedHostSetting(definition.key)),
      tab: 'sandbox',
      targetId: `host-setting-${definition.key}`,
      keywords: [definition.key, definition.env, 'all servers'],
    })),
    ...runtimes.map((runtime) => ({
      id: `runtime:${runtime}`,
      label: agentName(runtime),
      description: 'Choose the version for new tasks.',
      section: 'Agents',
      href: `/admin/agents#agent-version-${runtime}`,
      keywords: [runtime, 'agent versions', 'update'],
    })),
    ...(archiveAvailable
      ? staticItems(ARCHIVE_FIELDS, 'archive', 'Sandbox archives', 'sandbox')
      : []),
    ...staticItems(COMPUTE_FIELDS, 'compute', 'Compute', 'compute'),
    ...SERVER_PAGES,
    ...staticItems(CLOUDLAB_FIELDS, 'cloudlab', 'Compute', 'compute'),
    ...staticItems(ADMIN_TOKEN_FIELDS, 'admin-tokens', 'Admin tokens', 'admin-tokens'),
  ];
}

/** Its text follows the administrator's language, as the page it opens does. */
export function providedModelsSearchItem(t: Translator, lang: string): SettingsSearchItem {
  return {
    id: 'provided-models:connections',
    lang,
    label: t('adminModels.search.label'),
    description: t('adminModels.search.description'),
    section: t('adminModels.tab'),
    href: '/admin/models',
    opens: t('adminModels.search.open', {
      label: t('adminModels.search.label'),
      section: t('adminModels.tab'),
    }),
    keywords: [
      'models',
      'provided models',
      'model connection',
      'API key',
      'Base URL',
      'budget',
      'daily budget',
      'price',
      'price per million tokens',
      'cost',
      'spend',
      'concurrency',
      'model relay',
      'usage',
    ],
  };
}

function normalizeSearch(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim();
}

/**
 * Searches setting metadata only, never saved values, defaults or drafts. The setting whose name is
 * exactly the query, or was before, comes first, because Enter opens the first result.
 */
export function searchSettingsItems(
  items: SettingsSearchItem[],
  query: string,
): SettingsSearchItem[] {
  const normalizedQuery = normalizeSearch(query);
  if (!normalizedQuery) return [];
  const terms = normalizedQuery.split(/\s+/);
  const rank = (item: SettingsSearchItem) => {
    const names = [item.label, item.formerLabel ?? ''].map(normalizeSearch);
    if (names.includes(normalizedQuery)) return 0;
    return names.some((name) => terms.every((term) => name.includes(term))) ? 1 : 2;
  };
  return items
    .filter((item) => {
      const text = normalizeSearch(
        [
          item.label,
          item.formerLabel ?? '',
          item.description,
          item.section,
          ...(item.keywords ?? []),
        ].join(' '),
      );
      return terms.every((term) => text.includes(term));
    })
    .map((item) => ({ item, rank: rank(item) }))
    .sort((a, b) => a.rank - b.rank)
    .map(({ item }) => item);
}
