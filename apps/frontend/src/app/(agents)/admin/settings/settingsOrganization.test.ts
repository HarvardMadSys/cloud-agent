import { describe, expect, it } from 'vitest';

import type { AdminSettingDefinition } from '@/lib/api/adminSettings';

import {
  applicationCategory,
  applicationCategoryTab,
  applicationSettingGroup,
  categoryTabKey,
  compareCategories,
  isAdvancedSetting,
  organizeCategory,
} from './settingsOrganization';

function definition(key: string, category: string): AdminSettingDefinition {
  return {
    key,
    category,
    label: key,
    description: '',
    kind: 'string',
    default: '',
    secret: false,
  };
}

function titled(groups: { title: string; fields: AdminSettingDefinition[] }[]) {
  return groups.map(({ title, fields }) => [title, fields.map(({ key }) => key)]);
}

describe('application settings organization', () => {
  it('places each registry category on its tab', () => {
    for (const [category, expected] of [
      ['Sign-in provider', 'Accounts'],
      ['Source control', 'Integrations'],
      ['MCP', 'Integrations'],
      ['Web search', 'Integrations'],
      ['Security', 'Operations'],
      ['Operations', 'Operations'],
    ]) {
      expect
        .soft(applicationCategory(definition('future.setting', category)), category)
        .toBe(expected);
    }
  });

  it('orders categories as the settings sections list them, with unknown categories after', () => {
    const categories = [
      'Operations',
      'Future',
      'Agent versions',
      'Content',
      'Accounts',
      'Sandbox',
      'Another',
      'CloudLab',
      'Integrations',
      'General',
    ];
    expect([...categories].sort(compareCategories)).toEqual([
      'General',
      'Accounts',
      'Content',
      'Integrations',
      'CloudLab',
      'Sandbox',
      'Agent versions',
      'Operations',
      'Future',
      'Another',
    ]);
  });

  it('keeps future categories and settings visible without inferring grouping from their names', () => {
    const field = definition('future.request_timeout_s', 'Future / category ✓');
    expect(applicationCategory(field)).toBe('Future / category ✓');
    expect(applicationSettingGroup(field)).toBe('Future / category ✓');
    expect(isAdvancedSetting(field)).toBe(false);
    expect(applicationCategory(definition('x', 'constructor'))).toBe('constructor');
  });

  it('puts uncategorized settings in General', () => {
    const field = definition('future.setting', '');
    expect(applicationCategory(field)).toBe('General');
    expect(applicationSettingGroup(field)).toBe('General');
  });

  it('groups the GitHub App and the agents’ commit co-author together', () => {
    const app = definition('github_app_id', 'Source control');
    const coauthor = definition('github_coauthor', 'Source control');
    expect(applicationCategory(app)).toBe(applicationCategory(coauthor));
    expect(applicationSettingGroup(app)).toBe('GitHub');
    expect(applicationSettingGroup(coauthor)).toBe('GitHub');
  });

  it('organizes settings into their related group', () => {
    for (const [key, group] of [
      ['web_base_url', 'Public addresses'],
      ['mcp_allow_private_targets', 'MCP connections'],
      ['mcp_registry_url', 'MCP'],
      ['mcp_github_client_id', 'MCP'],
    ]) {
      const field = definition(key, 'General');
      expect.soft(applicationSettingGroup(field), key).toBe(group);
    }
  });

  // Two cannot be replaced without re-encrypting what they protect.
  it('keeps the generated keys under Advanced', () => {
    for (const key of [
      'control_signing_secret',
      'source_control_encryption_key',
      'compute_encryption_key',
    ]) {
      expect.soft(isAdvancedSetting(definition(key, 'Security')), key).toBe(true);
    }
  });

  it('keeps related keys together regardless of whether they are read only', () => {
    const field = definition('source_control_encryption_key', 'Security');
    expect(applicationSettingGroup(field)).toBe('Signing and encryption keys');
    expect(applicationSettingGroup({ ...field, read_only: true })).toBe(
      'Signing and encryption keys',
    );
  });
});

describe('important settings and tuning', () => {
  it('shows the settings administrators change', () => {
    for (const key of ['site.app_name', 'attachments.max_user_bytes', 'compute.cloudlab_api_url']) {
      expect.soft(isAdvancedSetting(definition(key, '')), key).toBe(false);
    }
  });

  // One of each kind of tuning, and a limit and an address beside similar ones that stay in view.
  it('collapses tuning settings under Advanced', () => {
    for (const key of [
      'github_request_timeout_s',
      'compute.poll_seconds',
      'mcp_catalog_retry_seconds',
      'github_repository_cache_s',
      'accounts.login_per_15min',
      'attachments.staged_retention_hours',
      'mcp_allow_plain_http',
      'compute.registration_url',
    ]) {
      expect.soft(isAdvancedSetting(definition(key, '')), key).toBe(true);
    }
  });

  it('lists the settings administrators change first, whatever order the registry uses', () => {
    const fields = [
      'github_reload_interval_s',
      'github_repository_cache_s',
      'github_request_timeout_s',
      'gitlab_request_timeout_s',
      'repo_allowlist',
      'github_app_id',
      'github_app_private_key',
      'github_api_url',
      'gitlab_client_id',
      'github_coauthor',
    ].map((key) => definition(key, 'Source control'));

    const { groups, advanced } = organizeCategory(fields);
    expect(titled(groups)).toEqual([
      ['GitHub', ['github_app_id', 'github_app_private_key', 'github_coauthor']],
      ['Repository access', ['repo_allowlist']],
      ['GitLab', ['gitlab_client_id']],
    ]);
    expect(titled(advanced)).toEqual([
      [
        'GitHub API',
        [
          'github_api_url',
          'github_request_timeout_s',
          'github_repository_cache_s',
          'github_reload_interval_s',
        ],
      ],
      ['GitLab API', ['gitlab_request_timeout_s']],
    ]);
  });

  it('shows an unlisted setting after the listed groups, outside Advanced, in registry order', () => {
    const { groups, advanced } = organizeCategory([
      definition('goals.future_wait_s', 'Goals'),
      definition('goals.arm_after_seconds', 'Goals'),
      definition('log_level', 'Operations'),
      definition('goals.future_limit', 'Goals'),
    ]);
    expect(titled(groups)).toEqual([
      ['Logging', ['log_level']],
      ['Goals', ['goals.future_wait_s', 'goals.future_limit']],
    ]);
    expect(titled(advanced)).toEqual([['Goal scheduling', ['goals.arm_after_seconds']]]);
  });
});

describe('settings tab keys', () => {
  it('keys a category tab by its name in lower case, and a hosted one by its tab', () => {
    expect(
      ['General', 'Accounts', 'Content', 'Integrations', 'Operations'].map(categoryTabKey),
    ).toEqual(['general', 'accounts', 'content', 'integrations', 'operations']);
    expect(categoryTabKey('Future / category ✓')).toBe('future-category');
    expect(categoryTabKey('Données 2')).toBe('données-2');
    expect(applicationCategoryTab('Sandbox')).toBe('sandbox');
    expect(applicationCategoryTab('Agent versions')).toBe('versions');
  });

  it("never gives a category a key of the page's own tabs", () => {
    expect(
      ['sandbox', 'Models', 'compute', 'Versions', 'Application', '✓'].map(categoryTabKey),
    ).toEqual([
      'sandbox-category',
      'models-category',
      'compute-category',
      'versions-category',
      'application-category',
      'other-category',
    ]);
  });
});
