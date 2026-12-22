import type { AdminSettingDefinition } from '@/lib/api/adminSettings';

/**
 * Registry categories mapped to the tab that shows them. Any other category is
 * its own tab. Small categories share a tab, so no tab holds a setting or two.
 */
const CATEGORY_NAMES = new Map([
  ['Appearance', 'General'],
  ['Sign-in', 'General'],
  ['Sign-in provider', 'Accounts'],
  ['Attachments', 'Content'],
  ['Skills', 'Content'],
  ['Source control', 'Integrations'],
  ['MCP', 'Integrations'],
  ['Web search', 'Integrations'],
  ['Security', 'Operations'],
  ['Goals', 'Operations'],
  ['Database tools', 'Operations'],
  ['Execution', 'Sandbox'],
  ['Compute', 'CloudLab'],
]);

/**
 * Categories in the order the settings navigation lists their tabs (see
 * settingsSections.ts): the workspace itself, then integrations, sandbox
 * servers and the deployment's operation. Categories not listed here follow,
 * in the order the registry first names them.
 */
const CATEGORY_ORDER = [
  'General',
  'Accounts',
  'Content',
  'Integrations',
  'CloudLab',
  'Sandbox',
  'Agent versions',
  'Operations',
];

interface SettingGroup {
  title: string;
  keys: string[];
  /** Tuning most deployments keep at its defaults, shown under a collapsed Advanced section. */
  advanced?: true;
}

// Keys are listed explicitly so a new setting remains visible until its
// presentation has been considered: an unlisted key joins the group named after
// its registry category, outside Advanced and after every key listed here.
// Within a category, groups and keys appear in the order listed here, so the
// settings administrators change most come first. Timeouts, polling and retry
// intervals, cache lifetimes, rate limits, retention and low-level transport
// switches are advanced. An advanced group never takes a registry category's
// name, so an unlisted setting can never join a collapsed group.
const SETTING_GROUPS: SettingGroup[] = [
  // General
  {
    title: 'Branding',
    keys: ['site.app_name', 'site.org_name', 'site.org_url'],
  },
  {
    title: 'Public addresses',
    keys: ['web_base_url', 'public_api_url'],
  },
  {
    title: 'Navigation links',
    keys: ['site.status_url', 'site.docs_url', 'site.contact_url'],
  },
  // Accounts
  {
    title: 'Sign-up and approval',
    keys: [
      'accounts.signup_enabled',
      'accounts.require_email_verification',
      'accounts.approval_policy',
      'accounts.signup_admin_notify',
      'accounts.signup_notify_emails',
      'accounts.terms_url',
      'accounts.terms_text',
      'accounts.admin_emails',
      'accounts.session_ttl_days',
    ],
  },
  {
    title: 'Account email',
    keys: [
      'accounts.email_provider',
      'accounts.smtp_host',
      'accounts.smtp_port',
      'accounts.smtp_username',
      'accounts.smtp_password',
      'accounts.smtp_from',
      'accounts.smtp_security',
      'accounts.tencent_ses_region',
      'accounts.tencent_ses_from_email',
      'accounts.tencent_ses_from_name',
      'accounts.tencent_ses_template_verification',
      'accounts.tencent_ses_template_verification_code',
      'accounts.tencent_ses_template_password_reset',
      'accounts.tencent_ses_template_approval',
      'accounts.tencent_ses_template_rejection',
      'accounts.tencent_ses_template_admin_signup',
      'accounts.tencent_ses_template_notice',
    ],
  },
  {
    title: 'Phone sign-in',
    keys: [
      'accounts.sms_enabled',
      'accounts.sms_provider',
      'accounts.sms_default_country_code',
      'accounts.sms_allowed_prefixes',
      'accounts.tencent_sms_region',
      'accounts.tencent_sms_app_id',
      'accounts.tencent_sms_sign_name',
      'accounts.tencent_sms_template_id',
    ],
  },
  {
    title: 'Tencent Cloud credentials',
    keys: ['accounts.tencent_secret_id', 'accounts.tencent_secret_key', 'accounts.tencent_token'],
  },
  {
    title: 'Captcha',
    keys: ['accounts.turnstile_site_key', 'accounts.turnstile_secret_key'],
  },
  // Sign-in provider (its own registry category, on the Accounts tab)
  {
    title: 'Sign-in provider',
    keys: [
      'sign_in_provider.name',
      'sign_in_provider.authorize_url',
      'sign_in_provider.token_url',
      'sign_in_provider.jwks_url',
      'sign_in_provider.issuer',
      'sign_in_provider.client_id',
      'sign_in_provider.approve_new_accounts',
    ],
  },
  {
    title: 'Sign-in and sign-up limits',
    advanced: true,
    keys: [
      'accounts.login_per_15min',
      'accounts.login_account_per_15min',
      'accounts.login_ip_per_hour',
      'accounts.signup_per_hour',
      'accounts.signup_per_day',
      'accounts.signup_require_resolved_ip',
      'accounts.unresolved_signup_per_hour',
      'accounts.unresolved_signup_per_day',
    ],
  },
  {
    title: 'Phone sign-in limits',
    advanced: true,
    keys: [
      'accounts.sms_code_ttl_s',
      'accounts.sms_send_cooldown_s',
      'accounts.sms_send_per_phone_hour',
      'accounts.sms_send_per_phone_day',
      'accounts.sms_send_per_ip_hour',
      'accounts.sms_send_per_ip_day',
      'accounts.sms_max_attempts',
      'accounts.sms_verify_per_phone_15min',
      'accounts.sms_verify_per_ip_hour',
    ],
  },
  // Source control
  {
    title: 'GitHub',
    keys: [
      'github_app_id',
      'github_app_client_id',
      'github_app_client_secret',
      'github_app_private_key',
      'github_app_install_url',
      'github_coauthor',
    ],
  },
  {
    title: 'Repository access',
    keys: ['repo_allowlist'],
  },
  {
    title: 'GitLab',
    keys: ['gitlab_client_id', 'gitlab_client_secret', 'gitlab_redirect_uri'],
  },
  {
    title: 'GitHub API',
    advanced: true,
    keys: [
      'github_api_url',
      'github_request_timeout_s',
      'github_repository_cache_s',
      'github_reload_interval_s',
    ],
  },
  {
    title: 'GitLab API',
    advanced: true,
    keys: ['gitlab_request_timeout_s'],
  },
  // MCP: the catalog and GitHub's sign-in for MCP servers, in one group so it
  // is never mistaken for the GitHub App above it.
  {
    title: 'MCP',
    keys: ['mcp_registry_url', 'mcp_github_client_id', 'mcp_github_client_secret'],
  },
  {
    title: 'MCP catalog refresh',
    advanced: true,
    keys: [
      'mcp_catalog_sync_seconds',
      'mcp_catalog_retry_seconds',
      'mcp_catalog_sync_timeout_s',
      'mcp_catalog_request_timeout_s',
      'mcp_catalog_storage_timeout_s',
    ],
  },
  {
    title: 'MCP connections',
    advanced: true,
    keys: [
      'mcp_public_base_url',
      'mcp_request_timeout_s',
      'mcp_connect_timeout_s',
      'mcp_metadata_timeout_s',
      'mcp_allow_private_targets',
      'mcp_allow_plain_http',
    ],
  },
  // Web search
  {
    title: 'Web search',
    keys: ['web_search_provider', 'serper_api_key', 'brave_search_api_key', 'parallel_api_key'],
  },
  // Content
  {
    title: 'Attachments',
    keys: [
      'attachments.max_file_bytes',
      'attachments.max_total_bytes',
      'attachments.max_files',
      'attachments.max_user_bytes',
    ],
  },
  {
    title: 'Skills',
    keys: [
      'skills.max_skill_bytes',
      'skills.max_selection_bytes',
      'skills.max_selected',
      'skills.max_library',
    ],
  },
  {
    title: 'Abandoned uploads',
    advanced: true,
    keys: ['attachments.staged_retention_hours'],
  },
  // Operations, with Security after the settings administrators change most.
  // Its keys are generated on first start and stay under Advanced: two cannot
  // be replaced without re-encrypting what they protect, and replacing the
  // signing key means re-enrolling every host.
  {
    title: 'Logging',
    keys: ['log_level', 'log_format'],
  },
  {
    title: 'Turn limits',
    keys: ['turns.max_running_per_user', 'turns.max_queued_per_user'],
  },
  {
    title: 'Alerts',
    keys: ['alert_webhook_url'],
  },
  {
    title: 'Database tools',
    keys: ['pgadmin_url', 'pgadmin_public_url', 'database_backup_download'],
  },
  {
    title: 'Signing and encryption keys',
    advanced: true,
    keys: ['control_signing_secret', 'source_control_encryption_key', 'compute_encryption_key'],
  },
  {
    title: 'Session security',
    advanced: true,
    keys: ['session_cookie_secure', 'trust_proxy_headers'],
  },
  {
    title: 'Alert timing',
    advanced: true,
    keys: ['queue_alert_after_s', 'queue_monitor_interval_s', 'queue_alert_cooldown_s'],
  },
  {
    title: 'Job recovery',
    advanced: true,
    keys: ['max_attempts', 'residency_ttl_s'],
  },
  {
    title: 'Goal scheduling',
    advanced: true,
    keys: [
      'goals.arm_after_seconds',
      'goals.stalled_after_seconds',
      'goals.max_wakeup_attempts',
      'goals.wakeup_backoff_seconds',
      'goals.wakeup_backoff_max_seconds',
    ],
  },
  {
    title: 'Usage and history',
    advanced: true,
    keys: ['capacity_history_retention_s'],
  },
  {
    title: 'Main API',
    advanced: true,
    keys: ['api_docs', 'streams.max_per_user'],
  },
  // Agent versions
  {
    title: 'Package registry',
    keys: ['runtime_registry_url'],
  },
  // Sandbox
  {
    title: 'Isolation',
    keys: ['default_execution_profile'],
  },
  {
    title: 'Sandbox managers',
    keys: ['sandbox_manager_token', 'sandbox_manager_url_allowed_hosts'],
  },
  // CloudLab
  {
    title: 'CloudLab API',
    keys: ['compute.cloudlab_api_url'],
  },
  {
    title: 'Managed servers',
    advanced: true,
    keys: ['compute.registration_url', 'compute.poll_seconds', 'compute.observation_seconds'],
  },
  // Model sign-in (on the Models tab)
  {
    title: 'Provider sign-in',
    keys: [
      'model_sign_in.name',
      'model_sign_in.authorize_url',
      'model_sign_in.key_url',
      'model_sign_in.account_url',
      'model_sign_in.base_url',
      'model_sign_in.models',
      'model_sign_in.secret',
    ],
  },
  // Bring your own subscription (on the Models tab)
  {
    title: 'Bring your own subscription',
    keys: [
      'subscription.claude_code.enabled',
      'subscription.codex.enabled',
      'subscription.grok.enabled',
      'subscription.muse.enabled',
      'subscription.antigravity.enabled',
    ],
  },
];

interface SettingPlacement {
  group: string;
  advanced: boolean;
  /** Position among the listed settings; every unlisted setting shares the last. */
  rank: number;
}

const PLACEMENTS = new Map<string, SettingPlacement>();
for (const { title, keys, advanced = false } of SETTING_GROUPS) {
  for (const key of keys) PLACEMENTS.set(key, { group: title, advanced, rank: PLACEMENTS.size });
}

function placement(definition: AdminSettingDefinition): SettingPlacement {
  return (
    PLACEMENTS.get(definition.key) ?? {
      group: definition.category || 'General',
      advanced: false,
      rank: PLACEMENTS.size,
    }
  );
}

/**
 * Application settings categories shown on another tab rather than their own,
 * because that tab already describes what they configure. Their groups join
 * that tab's own cards, and `section` names the tab in search results.
 */
export const HOSTED_CATEGORIES: ReadonlyMap<string, { tab: string; section: string }> = new Map([
  ['Agent versions', { tab: 'versions', section: 'Agent versions' }],
  ['Sandbox', { tab: 'sandbox', section: 'Sandbox' }],
  ['CloudLab', { tab: 'compute', section: 'Compute' }],
  ['Model sign-in', { tab: 'models', section: 'Models' }],
  ['Bring your own subscription', { tab: 'models', section: 'Models' }],
]);

/**
 * The keys of the tabs the page adds itself, each of which hosts categories,
 * and of the tab that stands in for the categories while they load.
 */
const PAGE_TABS = new Set([
  'application',
  ...[...HOSTED_CATEGORIES.values()].map(({ tab }) => tab),
]);

/**
 * The key in the address bar (`?tab=accounts`) of a category shown on a tab of
 * its own: its name in lower case, words joined by hyphens, like the keys of
 * the page's own tabs (`models`, `compute`, `sandbox`, `versions`). A category
 * named like one of those gets a key of its own.
 */
export function categoryTabKey(category: string): string {
  const key =
    category
      .toLowerCase()
      .match(/[\p{L}\p{N}]+/gu)
      ?.join('-') ?? '';
  return !key || PAGE_TABS.has(key) ? `${key || 'other'}-category` : key;
}

/** The settings tab that shows an application settings category. */
export function applicationCategoryTab(category: string): string {
  return HOSTED_CATEGORIES.get(category)?.tab ?? categoryTabKey(category);
}

/** How a category's key began in links made before keys were lower case. */
const EARLIER_CATEGORY_KEY = 'application-';

/**
 * The tab a link's `?tab=` names, by its key now, given the keys of the tabs
 * the page shows. Earlier links named a category's tab `application-` and the
 * category's name, percent-encoded (`application-Accounts`); they open the tab
 * that shows that category. A key one of the tabs has opens that tab, though it
 * may begin the same way (`application-logs` for a category `Application logs`).
 */
export function requestedSettingsTab(key: string | null, tabs: readonly string[]): string | null {
  if (!key?.startsWith(EARLIER_CATEGORY_KEY) || tabs.includes(key)) return key;
  let category = key.slice(EARLIER_CATEGORY_KEY.length);
  try {
    // A link's query may come back decoded, or encoded once more.
    category = decodeURIComponent(category);
  } catch {
    // A malformed name stays as it is and names no tab, so the first opens.
  }
  return applicationCategoryTab(applicationCategoryName(category));
}

export function applicationCategoryName(category: string): string {
  return CATEGORY_NAMES.get(category) ?? (category || 'General');
}

export function applicationCategory(definition: AdminSettingDefinition): string {
  return applicationCategoryName(definition.category);
}

/** Sorts categories into the order their tabs appear; others keep their order, after. */
export function compareCategories(first: string, second: string): number {
  const rank = (category: string) => {
    const index = CATEGORY_ORDER.indexOf(category);
    return index === -1 ? CATEGORY_ORDER.length : index;
  };
  return rank(first) - rank(second);
}

export function applicationSettingGroup(definition: AdminSettingDefinition): string {
  return placement(definition).group;
}

/** Whether a setting belongs under its category's collapsed Advanced section. */
export function isAdvancedSetting(definition: AdminSettingDefinition): boolean {
  return placement(definition).advanced;
}

interface OrganizedGroup {
  title: string;
  fields: AdminSettingDefinition[];
}

/**
 * One category's settings in groups: the groups an administrator changes most
 * first, in the order listed above, then any unlisted ones in registry order;
 * the advanced groups separately, in the same order.
 */
export function organizeCategory(definitions: AdminSettingDefinition[]): {
  groups: OrganizedGroup[];
  advanced: OrganizedGroup[];
} {
  const ranked = definitions
    .map((definition, index) => ({ definition, index, ...placement(definition) }))
    .sort((first, second) => first.rank - second.rank || first.index - second.index);
  const collect = (advanced: boolean) => {
    const groups = new Map<string, AdminSettingDefinition[]>();
    for (const entry of ranked) {
      if (entry.advanced !== advanced) continue;
      groups.set(entry.group, [...(groups.get(entry.group) ?? []), entry.definition]);
    }
    return [...groups].map(([title, fields]) => ({ title, fields }));
  };
  return { groups: collect(false), advanced: collect(true) };
}
