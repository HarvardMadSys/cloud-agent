// What the control plane answers for every admin page a link in the console opens, for browser
// fixtures: a deployment in use, so each page has something that only its answer can show.

import { type Page } from '@playwright/test';
import {
  startupPage,
  startupSummary,
} from '../src/app/(agents)/admin/measurements/startups/startupTestFixtures';
import { account, answerTo, settings } from './adminPages';
import { usageAnswer } from './adminUsageFixtures';

const HOUR = 3_600_000;
const iso = (hoursAgo: number) => new Date(Date.now() - hoursAgo * HOUR).toISOString();
const MODEL = 'claude-sonnet-4-5-20250929';

const auditEntry = {
  id: 1,
  action: 'agent.runner_host.drain',
  category: 'servers',
  kind: 'change',
  actor_id: 'admin:browser-owner',
  actor_type: 'admin',
  actor_account_id: 'browser-owner',
  actor_label: 'lead@example.test',
  actor_deleted: false,
  actor_erased: false,
  admin_ip: '203.0.113.9',
  target_user_id: null,
  subject_label: null,
  subject_deleted: false,
  subject_erased: false,
  target_type: 'host',
  target_id: 'runner-a',
  target_label: null,
  details: { host: 'runner-a' },
  success: true,
  outcome: 'applied',
  result: null,
  result_at: null,
  progress_at: null,
  reason: null,
  created_at: iso(3),
};

const sessions = {
  conversations: Array.from({ length: 50 }, (_, index) => ({
    thread_id: `thread_${index}`,
    title: `Fixture session ${index}`,
    user_id: account(index % 9).id,
    repo: 'example/cloud-agent',
    project_name: null,
    project_repositories: [],
    created_at: iso(index + 2),
    last_activity_at: iso(index),
    last_matching_turn_at: iso(index),
    archived_at: null,
    deleted_at: null,
    state: 'succeeded',
    turn_count: 3,
    latest_job_id: `ajob_${index}`,
    latest_turn_no: 3,
    latest_turn_state: 'succeeded',
    latest_runtime: 'claude-code',
    latest_model: MODEL,
  })),
  next_cursor: null,
  since: iso(168),
  until: iso(0),
};

const team = {
  id: 'ateam_1',
  name: 'Fixture team',
  state: 'active',
  owner: {
    user_id: account(0).id,
    display_name: 'Fixture owner',
    email: account(0).email,
    avatar_data_url: '',
  },
  owner_standing: 'active',
  member_count: 4,
  admin_count: 1,
  pending_request_count: 0,
  created_at: iso(700),
  deleted_at: null,
};

const operation = 'terminal.open';
const sample = {
  measurement_id: 'msm_0',
  interaction_id: 'msm_0',
  job_id: 'ajob_1',
  thread_id: 'thread_1',
  host_id: 'host-a',
  operation,
  request_kind: operation,
  coverage_scope: 'server_request',
  duration_us: 2_500,
  outcome: 'completed',
  collection_complete: true,
  startup_path: null,
  runtime_id: null,
  runtime_version: null,
  execution_profile: null,
  observed_at: iso(1),
  received_at: iso(1),
};
const timings = {
  group: {
    operation,
    request_kind: operation,
    boundary_version: 1,
    coverage_scope: 'server_request',
    startup_path: null,
    runtime_id: null,
    runtime_version: null,
    execution_profile: null,
  },
  sample_count: 4321,
  eligible_count: 4321,
  incomplete_count: 0,
  failed_count: 0,
  p50_us: 2_500,
  p95_us: 9_000,
  min_us: 500,
  max_us: 20_000,
};

const LONG = 'a-name-without-a-break-that-is-wider-than-a-phone-'.repeat(2);
const turn = {
  id: 'ajob_1',
  title: LONG,
  thread_id: 'thread_1',
  turn_no: 1,
  user_id: account(0).id,
  repo: `example/${LONG}`,
  project_name: null,
  project_repositories: [],
  runtime: 'claude-code',
  model: MODEL,
  reasoning_effort: null,
  execution_profile: 'untrusted-kata-v1',
  state: 'failed',
  created_at: iso(3),
  updated_at: iso(2),
  hosts: ['host-a'],
  physical_hosts: ['atlas'],
  tool_calls: 2,
  resource_summary: null,
};
const sandbox = {
  ...(answerTo('sandboxes', 'many') as { sandboxes: Record<string, unknown>[] }).sandboxes[0],
  id: 'sandbox-1',
  title: LONG,
};

export const TURN_DETAIL = {
  run: turn,
  attempts: [],
  usage: {
    runtime: {
      source: 'runtime',
      input_tokens: null,
      output_tokens: null,
      cache_read_tokens: null,
    },
  },
  session_statistics: null,
  sandbox_id: sandbox.id,
  failure: { reason: 'agent_exited', exit_code: 137 },
};

/** A healthy writer of samples. */
export const NOTHING_LOST = {
  counts: {
    rejected: 0,
    conflict: 0,
    dropped_full: 0,
    dropped_timeout: 0,
    dropped_shutdown: 0,
    failed: 0,
  },
};

/** Each read's answer, by its path under `/api`. */
const ANSWERS: Record<string, unknown> = {
  '/admin/agent/settings': settings(),
  '/admin/agent/queue-status': answerTo('queue', 'many'),
  '/admin/agent/overview': answerTo('overview', 'many'),
  '/admin/agent/overview/security-checks': answerTo('security', 'many'),
  '/admin/agent/servers': answerTo('servers', 'many'),
  '/admin/agent/runner-hosts': answerTo('hosts', 'many'),
  '/admin/agent/runtime-upgrades': answerTo('upgrades', 'many'),
  ...Object.fromEntries(
    ['claude-code', 'codex'].map((runtime) => [
      `/admin/agent/runtime-upgrades/${runtime}/versions`,
      { runtime, versions: [], deprecated: null, error: null },
    ]),
  ),
  '/admin/agent/runner-hosts/compute-000/capacity-history': answerTo('capacityHistory', 'many'),
  '/admin/agent/compute-providers': answerTo('providers', 'many'),
  '/admin/agent/compute-connections': answerTo('connections', 'many'),
  '/admin/agent/compute-deployment-profiles': answerTo('setups', 'many'),
  '/admin/agent/compute-automatic-setup': answerTo('setupStatus', 'many'),
  '/admin/agent/compute-operations': answerTo('operations', 'many'),
  '/admin/agent/compute-autoscaling/cloudlab': answerTo('autoScaling', 'many'),
  '/admin/agent/sandboxes': answerTo('sandboxes', 'many'),
  '/admin/agent/database/tables': answerTo('tables', 'many'),
  '/admin/agent/database-tools': answerTo('pgAdmin', 'many'),
  '/admin/agent/database-backup': answerTo('backup', 'many'),
  '/admin/agent/configuration': answerTo('configuration', 'many'),
  '/admin/agent/configuration/history': answerTo('recentSaves', 'many'),
  '/admin/agent/audit-log': {
    entries: [auditEntry],
    next_before: null,
    write_failures: { count: 0, latest_at: null },
  },
  '/admin/agent/teams': { teams: [team], next_before: null },
  '/admin/agent/conversations': sessions,
  '/admin/agent/startups/summary': startupSummary(),
  '/admin/agent/startups': startupPage(),
  '/admin/agent/profiling-runs': {
    runs: [{ run_id: 'prun-1', target: { host: 'host-a' }, created_at: iso(24) }],
  },
  '/admin/agent/profiling-runs/prun-1/summary': { groups: [timings] },
  '/admin/agent/measurements': {
    measurements: [sample],
    count: 1,
    limit: 50,
    next_cursor: null,
  },
  '/admin/agent/measurement-writer': NOTHING_LOST,
  '/admin/agent/profiling-control': {
    revision: 3,
    configured: true,
    status: 'off',
    run: null,
    run_active: false,
    last_stopped_run: null,
    stored_samples: 0,
    sync_note: '',
    operations: { selectable: {} },
  },
  '/admin/agent/admin-tokens': { tokens: [], default_expiry_days: 90, max_expiry_days: 365 },
  '/admin/agent/operator-model-connections': answerTo('modelConnections', 'few'),
  '/admin/agent/operator-model-connections/oconn_0/usage': answerTo('modelUsage', 'few'),
  '/v1/admin/accounts': answerTo('accounts', 'many'),
  '/v1/admin/accounts/listed-administrators': answerTo('listed', 'many'),
  '/v1/admin/accounts/signup-domains': { domains: [], approval_policy: 'manual' },
  '/v1/admin/account-mail': { broadcasts: [], total: 0 },
  [`/v1/admin/accounts/${account(0).id}`]: account(0),
  [`/v1/admin/accounts/${account(0).id}/credentials`]: { credentials: [] },
  '/admin/agent/teams/ateam_1': {
    team: { ...team, name: LONG },
    members: [],
    join_requests: [],
    invitations: { open: 0, expired: 0, claimed: 0, revoked: 0 },
    departed_member_count: 0,
  },
  '/admin/agent/teams/ateam_1/audit-events': { events: [], next_before: null },
  '/admin/agent/conversations/thread_1': {
    conversation: { ...sessions.conversations[1], title: LONG },
    turns: [{ ...turn, matches_filters: true, fork_source_job_id: null }],
    next_cursor: null,
  },
  '/admin/agent/runs/ajob_1': TURN_DETAIL,
  '/admin/agent/sandboxes/sandbox-1': {
    sandbox,
    members: [],
    deletion_attempts: [],
    latest_checkpoint: null,
    terminal_activity_error: null,
    observed_at: iso(0),
  },
  '/admin/agent/sandboxes/sandbox-1/history': {
    sandbox,
    members: [],
    member_history_count: 0,
    member_history_truncated: false,
    events: [],
    observed_at: iso(0),
    next_cursor: null,
    latest_checkpoint: null,
  },
};

/**
 * Each admin page a tab opens: the heading over it, its address, and words that only its answers
 * can put on it.
 */
export const ADMIN_TABS = [
  { name: 'Overview', path: '/admin', heading: 'Overview', answered: '87' },
  { name: 'Users', path: '/admin/users', heading: 'Users', answered: 'Researcher 2' },
  { name: 'Usage', path: '/admin/usage', heading: 'Usage', answered: MODEL },
  { name: 'Security', path: '/admin/security', heading: 'Security', answered: 'Status page' },
  {
    name: 'Audit log',
    path: '/admin/audit',
    heading: 'Audit log',
    answered: 'Paused new work on runner-a',
  },
  { name: 'Servers', path: '/admin/servers', heading: 'Servers', answered: 'cloudlab-node-7' },
  {
    name: 'Sandboxes',
    path: '/admin/sandboxes',
    heading: 'Sandboxes',
    answered: 'Fix the flaky scheduler test 1',
  },
  { name: 'Agents', path: '/admin/agents', heading: 'Agents', answered: 'Default (2.1.0)' },
  {
    name: 'Models',
    path: '/admin/models',
    heading: 'Models',
    answered: 'Estimated cost in the last 7 days: $48.20',
  },
  { name: 'Activity', path: '/admin/activity', heading: 'Activity', answered: 'Fixture session 1' },
  { name: 'Measurements', path: '/admin/measurements', heading: 'Measurements', answered: '1,644' },
  {
    name: 'Database',
    path: '/admin/database',
    heading: 'Database',
    answered: 'agent_table_with_a_long_name_0',
  },
  {
    name: 'Settings',
    path: '/admin/settings',
    heading: 'Settings',
    answered: 'Settings',
  },
] as const;

/** The pages of one account, team, session, turn, sandbox and server, in the same terms. */
export const ADMIN_DETAILS = [
  { name: 'Account', path: `/admin/users/${account(0).id}`, answered: 'Connected credentials' },
  { name: 'Team', path: '/admin/users/teams/ateam_1', answered: LONG },
  { name: 'Session', path: '/admin/sessions/thread_1', answered: LONG },
  { name: 'Turn', path: '/admin/runs/ajob_1', answered: 'It exited with code 137' },
  { name: 'Sandbox', path: '/admin/sandboxes/sandbox-1', answered: LONG },
  { name: 'Server', path: '/admin/servers/alloc-0', answered: 'exp-0' },
  { name: 'Server settings', path: '/admin/servers/alloc-0/settings', answered: 'Turns at once' },
  { name: 'Server lease', path: '/admin/servers/alloc-0/lease', answered: 'Save renewal policy' },
  {
    name: 'Server history',
    path: '/admin/servers/alloc-0/history',
    answered: 'Paused new work on runner-a',
  },
];

/**
 * Signs in an administrator and answers every read of the admin pages. `ready` is awaited before
 * each answer, with the path under `/api`; the list returned holds the paths asked for so far.
 */
export async function routeAdmin(
  page: Page,
  ready: (path: string) => Promise<void> = async () => {},
): Promise<string[]> {
  const asked: string[] = [];
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
  const answer = (url: URL, path: string) => {
    if (path === '/admin/agent/usage') return usageAnswer(url.searchParams).answer;
    if (path === '/v1/admin/accounts/lookup')
      return {
        accounts: Array.from({ length: 50 }, (_, index) => account(index)).filter(({ id }) =>
          url.searchParams.getAll('id').includes(id),
        ),
      };
    if (path === '/v1/admin/accounts' && url.searchParams.has('admin'))
      return answerTo('administrators', 'many');
    return ANSWERS[path];
  };
  for (const pattern of ['**/api/admin/**', '**/api/v1/admin/**'])
    await page.route(pattern, async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const path = url.pathname.slice('/api'.length);
      const json = answer(url, path);
      if (request.method() !== 'GET' || json === undefined) return route.fallback();
      asked.push(path);
      await ready(path);
      // The page may have left, and its request with it.
      return route.fulfill({ json }).catch(() => undefined);
    });
  return asked;
}
