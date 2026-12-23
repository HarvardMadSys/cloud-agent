// What the control plane answers for every settings page, for browser fixtures: an account that has
// used all of them, so each page has something that only its answer can show.

import { type Page } from '@playwright/test';
import { chatOnly, connectionList, connectionView } from './modelConnectionFixtures';
import { BUSY_ACCOUNT } from './usageSettingsFixtures';

const environment = {
  id: 'env-1',
  name: 'Fixture environment',
  repo: 'fixture/repository',
  revision: 3,
  variables: [{ name: 'REGION', secret: false, phase: 'both', value: 'us-east' }],
  setup_script: '',
  start_script: '',
  verify_script: '',
  actions: [],
  is_default: true,
  can_edit: true,
};

const memory = (id: string, repo: string | null, content: string) => ({
  id,
  repo,
  content,
  origin: 'manual',
  version: 1,
  last_used_at: null,
});

const scope = (repo: string | null, content: string) => ({
  repo,
  enabled: true,
  native_import: false,
  memories: [memory(repo ?? 'user', repo, content)],
  pending: [],
  archived: [],
  archived_next_cursor: null,
});

const mcpConnection = {
  id: 1,
  label: 'Fixture tools',
  template: null,
  transport: 'http',
  location: 'remote',
  url: 'https://mcp.example.org',
  argv: [],
  auth_kind: 'none',
  status: 'connected',
  enabled: true,
  error_kind: null,
  error_detail: null,
  account_label: null,
  has_credential: false,
  secret_hint: null,
  config_revision: 1,
  server_name: 'fixture',
  server_version: '1',
  protocol_version: '2025-06-18',
  tool_count: 4,
  resource_count: 0,
  prompt_count: 0,
};

const sshServer = {
  id: 'ssh-1',
  name: 'fixture-server',
  description: '',
  address: '192.0.2.10',
  port: 22,
  username: 'dev',
  status: 'ready',
  pinned_address: '192.0.2.10',
  host_key: null,
  scan: null,
  install_command: 'true',
  pending_public_key: null,
  pending_install_command: null,
  last_check_error: null,
  last_check_message: null,
  revision: 1,
};

const member = {
  user_id: 'browser-owner',
  display_name: 'Fixture Member',
  email: 'browser@example.invalid',
  avatar_data_url: '',
  role: 'owner',
};

/** Each read's answer, by its path under `/api/v1`. */
const ANSWERS: Record<string, unknown> = {
  '/agent/profile': {
    email: 'browser@example.invalid',
    first_name: 'Browser',
    last_name: 'Owner',
    image_data_url: null,
    companion_data_url: null,
    revision: 1,
  },
  '/auth/account': {
    locale: null,
    email: 'browser@example.invalid',
    email_verified: true,
    login_name: 'fixture-login',
    phone: null,
    has_password: true,
    identity_verified: true,
    user_name: 'Browser',
    label: 'browser@example.invalid',
  },
  '/auth/options': {
    signup_enabled: true,
    phone_signup_enabled: false,
    email_delivery: true,
    require_email_verification: true,
    phone: { enabled: false, default_country_code: '+1' },
    turnstile_site_key: '',
    terms_url: '',
    terms_text: '',
    setup_required: false,
    max_accounts_per_browser: 5,
  },
  '/agent/model-connections': connectionList([
    connectionView({
      id: 'mconn_fixture',
      name: 'Fixture connection',
      base_url: 'https://models.example.org/v1',
      model_status: [chatOnly('fixture-chat')],
    }),
  ]),
  '/agent/memories/projects': { projects: ['fixture/repository'] },
  '/agent/mcp/connections': { connections: [mcpConnection], templates: [] },
  '/agent/skills': { skills: [] },
  '/agent/integrations': {
    providers: [
      {
        provider: 'github',
        configured: true,
        connected: true,
        connect_url: null,
        manage_url: 'https://github.com/apps/fixture',
        capabilities: [],
        accounts: [{ id: '1', label: 'fixture-owner' }],
        repositories: [{ id: 'r', name: 'fixture/repository', web_url: null }],
        load_status: 'ready',
      },
    ],
    mcp: [],
  },
  '/agent/ssh-servers': { configured: true, servers: [sshServer] },
  '/agent/environments': {
    environments: [environment],
    globals: { ...environment, id: null, name: '', repo: null, revision: 0, variables: [] },
    snapshots_enabled: false,
  },
  '/agent/teams': {
    teams: [{ id: 'team-1', name: 'Fixture team', role: 'owner', revision: 1, member_count: 1 }],
  },
  '/agent/team-join-requests': { requests: [] },
  '/agent/teams/team-1/members': { members: [member] },
  '/agent/teams/team-1/invitations': { invitations: [] },
  '/agent/teams/team-1/join-requests': { requests: [] },
  '/agent/usage/containers': BUSY_ACCOUNT.containers,
  '/agent/usage/tokens': BUSY_ACCOUNT.tokens,
  '/agent/usage/resources': BUSY_ACCOUNT.resources,
  '/agent/usage/context': BUSY_ACCOUNT.context,
};

/** Each settings page: its link, its address, and words only its answers can put on it. */
export const SETTINGS_TABS = [
  { name: 'General', path: '/settings/my-settings', answered: 'browser@example.invalid' },
  { name: 'Account', path: '/settings/account', answered: 'fixture-login' },
  { name: 'Models', path: '/settings/models', answered: 'Fixture connection' },
  { name: 'Memory', path: '/settings/memory', answered: 'Remembered for the user.' },
  { name: 'Usage', path: '/settings/usage', answered: 'Compare the two samplers' },
  { name: 'Plugins & MCPs', path: '/settings/plugins', answered: 'Fixture tools' },
  { name: 'Integrations', path: '/settings/integrations', answered: 'fixture-owner' },
  { name: 'SSH connections', path: '/settings/ssh-connections', answered: 'fixture-server' },
  { name: 'Environments', path: '/settings/environments', answered: 'Fixture environment' },
  { name: 'Teams', path: '/settings/teams', answered: 'Fixture Member' },
] as const;

/**
 * Answers every read of the settings pages. `ready` is awaited before each answer, with the path
 * under `/api/v1`; the list returned holds the paths asked for so far.
 */
export async function routeSettings(
  page: Page,
  ready: (path: string) => Promise<void> = async () => {},
): Promise<string[]> {
  const asked: string[] = [];
  await page.route('**/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.slice('/api/v1'.length);
    const repo = url.searchParams.get('repo');
    const answer =
      path === '/agent/memories'
        ? scope(repo, repo ? 'Remembered for the project.' : 'Remembered for the user.')
        : ANSWERS[path];
    if (request.method() !== 'GET' || answer === undefined) return route.fallback();
    asked.push(path);
    await ready(path);
    // The page may have left, and its request with it.
    return route.fulfill({ json: answer }).catch(() => undefined);
  });
  return asked;
}
