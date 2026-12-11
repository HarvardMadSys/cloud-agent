import { describe, expect, it } from 'vitest';

import type { AdminSettingDefinition } from '@/lib/api/adminSettings';

import {
  applicationCategory,
  applicationCategoryName,
  applicationSettingGroup,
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
  // A mapped category, and one that is its own tab.
  it.each([
    ['Sign-in provider', 'Accounts'],
    ['Security', 'Security'],
  ])('places registry category %s on %s', (category, expected) => {
    expect(applicationCategory(definition('future.setting', category))).toBe(expected);
    expect(applicationCategoryName(category)).toBe(expected);
  });

  it('orders tabs as the settings navigation groups them, with unknown categories after', () => {
    const categories = [
      'Operations',
      'Future',
      'Security',
      'Content',
      'Accounts',
      'Web search',
      'Another',
      'MCP',
      'Source control',
      'General',
    ];
    expect([...categories].sort(compareCategories)).toEqual([
      'General',
      'Accounts',
      'Content',
      'Source control',
      'MCP',
      'Web search',
      'Security',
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
    expect(applicationCategoryName('constructor')).toBe('constructor');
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

  // A group shown in view, and one collapsed under Advanced.
  it.each([
    ['web_base_url', 'Public addresses'],
    ['mcp_allow_private_targets', 'MCP connections'],
  ])('organizes %s into its related group', (key, group) => {
    const field = definition(key, 'General');
    expect(applicationSettingGroup(field)).toBe(group);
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
  // An everyday setting, and a limit and an address that stay in view beside
  // the similar ones collapsed below.
  it.each(['site.app_name', 'attachments.max_user_bytes', 'compute.cloudlab_api_url'])(
    'shows %s among the settings administrators change',
    (key) => {
      expect(isAdvancedSetting(definition(key, ''))).toBe(false);
    },
  );

  // One of each kind of tuning: a timeout, a polling and a retry interval, a
  // cache lifetime, a rate limit, retention, a transport switch, and a limit
  // and an address beside similar ones that stay in view.
  it.each([
    'github_request_timeout_s',
    'compute.poll_seconds',
    'mcp_catalog_retry_seconds',
    'github_repository_cache_s',
    'accounts.login_per_15min',
    'attachments.staged_retention_hours',
    'mcp_allow_plain_http',
    'task_titles.max_chars',
    'compute.registration_url',
  ])('collapses the tuning setting %s under Advanced', (key) => {
    expect(isAdvancedSetting(definition(key, ''))).toBe(true);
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
    // An unlisted Goals setting does not join the collapsed Goal scheduling group.
    expect(titled(groups)).toEqual([
      ['Logging', ['log_level']],
      ['Goals', ['goals.future_wait_s', 'goals.future_limit']],
    ]);
    expect(titled(advanced)).toEqual([['Goal scheduling', ['goals.arm_after_seconds']]]);
  });
});
