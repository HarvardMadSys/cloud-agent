// A deployment whose Overview has something of everything: people who wait, a server that does not
// answer, failed turns, a lease whose renewal was refused and a setting that is missing.
import { type Page } from '@playwright/test';
import { host } from '../src/app/(agents)/admin/hosts/capacityTestFixtures';
import { account, settings } from './adminPages';
import { routeAdmin } from './adminTabFixtures';

const HOUR = 3_600_000;
const DAY = 24 * HOUR;

const NAMES = ['Ada Marsh', 'Ben Holt', 'Fay Corliss', 'Gil Arden', 'Hana Moss'];
const TURNS = [214, 140, 80, 77, 51];

/** A person on the Overview, by a place in `NAMES`. */
export const overviewUser = (index: number) => ({
  ...account(index),
  id: `01JF8Z6Q3V0R5K7N2M4P6T9${String(index).padStart(3, '0')}`,
  email: `${NAMES[index].split(' ')[0].toLowerCase()}@example.test`,
  identity: { label: NAMES[index], user_name: null, identity_verified: true },
});

const aggregate = (turns: number, tokens = turns * 37_500) => ({
  run_count: turns,
  totals: {
    tokens_in: Math.round(tokens * 0.96),
    tokens_out: Math.round(tokens * 0.04),
    cache_read: null,
    cache_write: null,
    reasoning: null,
  },
  unknown_rows: null,
  status_counts: { available: turns, partial: 0, pending: 0, unavailable: 0 },
  active_runs: 0,
});

/** How long a host has said nothing. The inventory and the pool read it from one record. */
const silence = (status: string) => (status === 'offline' ? 42.5 * 60_000 : 4_000);

export function overviewAnswers(now = Date.now()) {
  const iso = (time: number) => new Date(time).toISOString();
  const servers = [
    { name: 'maple', status: 'offline', left: 5 * DAY + HOUR },
    { name: 'elm', status: 'online', left: 2 * DAY + HOUR },
    { name: 'hazel', status: 'draining', left: 6 * DAY + HOUR },
    { name: 'birch', status: 'online', left: 11 * DAY + HOUR },
    { name: 'cedar', status: 'online', left: 16 * DAY + HOUR },
    { name: 'rowan', status: 'online', left: null },
  ];
  const renewed = { management_mode: 'manage', policy: { enabled: true }, rotation: {} };
  const event = (id: number, by: number, hours: number, over: object) => ({
    id,
    category: 'settings',
    kind: 'change',
    actor_id: `admin:${overviewUser(by).id}`,
    actor_type: 'admin',
    actor_account_id: overviewUser(by).id,
    actor_label: NAMES[by],
    actor_deleted: false,
    actor_erased: false,
    actor_token: null,
    admin_ip: '203.0.113.9',
    target_user_id: null,
    subject_label: null,
    subject_deleted: false,
    subject_erased: false,
    target_type: 'setting',
    target_id: 'application',
    target_label: null,
    details: null,
    success: true,
    outcome: 'applied',
    result: null,
    result_at: null,
    progress_at: null,
    reason: null,
    created_at: iso(now - hours * HOUR),
    ...over,
  });
  const setting = (key: string, previous: unknown, value: unknown) => ({
    action: 'agent.settings.update',
    details: { revision: 7, changes: { [key]: { previous, value } } },
  });
  const since = now - 7 * DAY;
  const first = Math.floor(since / DAY) * DAY;
  return {
    '/admin/agent/overview': {
      generated_at: iso(now),
      pending_applications: {
        count: 3,
        oldest_submitted_at: iso(now - 3 * DAY),
        names: ['Cleo Ferris', 'Dana Wick', 'Eli Thorne'],
      },
      turns: { running: 14, waiting: 0 },
      failed_turns: {
        count: 4,
        since: iso(now - DAY),
        until: iso(now),
        most_on: { host: 'compute-maple', name: 'node-0', count: 2 },
      },
      unfinished_deletions: { count: 0, oldest: [] },
      sensitive_events: [
        event(9, 0, 5, setting('accounts.signup_enabled', false, true)),
        event(8, 1, 27, {
          action: 'agent.runner_host.remove',
          target_type: 'host',
          target_id: 'compute-hazel',
          details: { host: 'compute-hazel' },
        }),
        event(7, 0, 50, {
          action: 'agent.local_account.suspend',
          target_type: 'account',
          target_id: 'acct-kit',
          target_user_id: 'acct-kit',
          subject_label: 'Kit Rowan',
        }),
        event(6, 0, 51, setting('compute.max_servers', 4, 6)),
        event(5, 1, 215, {
          action: 'agent.host_settings.set',
          target_type: 'host_settings',
          details: {
            changes: { sandbox_memory_mib: 8192 },
            old_values: { sandbox_memory_mib: 4096 },
          },
        }),
        event(4, 0, 230, {
          action: 'agent.local_signup_domain.add',
          target_type: 'signup_domain',
          target_id: 'example.test',
          details: { domain: 'example.test' },
        }),
      ],
    },
    '/admin/agent/runs': { runs: [], next_cursor: null, since: iso(now - DAY), until: iso(now) },
    '/admin/agent/runs/counts': {
      since: iso(now - DAY),
      until: iso(now),
      step_hours: 1,
      counts: [],
    },
    '/admin/agent/overview/security-checks': {
      generated_at: iso(now),
      checks: [
        {
          id: 'signup',
          status: 'warning',
          signup_open: true,
          approval: 'manual',
          signup_domains: 0,
          provider_approves: false,
        },
        {
          id: 'captcha',
          status: 'passed',
          signup_open: true,
          configured: true,
          site_key_set: true,
        },
        { id: 'alert_webhook', status: 'warning', setting: 'alert_webhook_url', configured: false },
        { id: 'status_page', status: 'warning', setting: 'site.status_url', configured: false },
        {
          id: 'admin_token_use',
          status: 'warning',
          token_set: true,
          actions: 3,
          latest_at: iso(now - 2 * HOUR),
          since: iso(now - 7 * DAY),
        },
        { id: 'weak_credentials', status: 'passed', credentials: [], minimum_bytes: 32 },
      ],
    },
    '/admin/agent/servers': {
      allocations: servers.map(({ name, left }) => ({
        id: `alloc-${name}`,
        name,
        provider_id: 'cloudlab',
        state: 'ready',
        external_id: `exp-${name}`,
        expires_at: left === null ? null : iso(now + left),
        expiration_known: left !== null,
        observed_at: iso(now),
        created_at: iso(now - 9 * DAY),
        revision: 1,
        desired_state: 'present',
        allowed_actions: [],
        blocked_reasons: [],
        nodes: [{ id: `node-${name}`, name: `node-${name}`, hosts: [`compute-${name}`] }],
        ...renewed,
      })),
      hosts: servers.map(({ name, status }) => ({
        host: `compute-${name}`,
        compute_node_id: `node-${name}`,
        allocation_id: `alloc-${name}`,
        retained_groups: 4,
        status,
        last_heartbeat_at: iso(now - silence(status)),
      })),
      active_host: null,
      observed_at: iso(now),
    },
    '/admin/agent/runner-hosts': {
      hosts: servers.map(({ name, status }) =>
        host({
          host: `compute-${name}`,
          status,
          slots_total: status === 'offline' ? 8 : 12,
          last_heartbeat_at: iso(now - silence(status)),
          seconds_since_seen: silence(status) / 1000,
        }),
      ),
      active_host: null,
      execution_profile: 'trusted-v1',
      host_settings: {},
      host_setting_definitions: [
        { key: 'sandbox_memory_mib', label: 'Memory', unit: 'MiB', default: 4096 },
      ],
      runtime_versions: {},
      observed_at: iso(now),
    },
    '/admin/agent/compute-operations': {
      operations: [
        {
          id: 'op-1',
          request_id: `renew:alloc-elm:${Math.floor((now + 2 * DAY + HOUR) / 1000)}:1`,
          kind: 'extend',
          allocation_id: 'alloc-elm',
          state: 'failed',
          step: 'extend',
          message: 'The provider refused the extension.',
          created_at: iso(now - HOUR),
          updated_at: iso(now - HOUR),
          allowed_actions: ['retry'],
          blocked_reasons: [],
          result: {},
        },
      ],
    },
    '/admin/agent/settings': {
      ...settings(),
      definitions: [
        { key: 'accounts.signup_enabled', label: 'Public sign-up', category: 'Accounts' },
        { key: 'compute.max_servers', label: 'Most servers', category: 'Compute' },
      ].map((definition) => ({ ...definition, kind: 'string', default: '', secret: false })),
    },
    '/admin/agent/audit-log': {
      entries: [],
      next_before: null,
      write_failures: { count: 0, latest_at: null },
    },
    '/admin/agent/usage': {
      summary: aggregate(664),
      days: [24, 88, 61, 34, 97, 142, 168, 50].map((turns, index) => ({
        date: iso(first + index * DAY).slice(0, 10),
        since: iso(Math.max(since, first + index * DAY)),
        until: iso(Math.min(now, first + (index + 1) * DAY)),
        usage: aggregate(turns),
      })),
      by_user: {
        group_count: 24,
        groups: TURNS.map((turns, index) => ({
          key: overviewUser(index).id,
          usage: aggregate(turns),
        })),
        other: { key: null, usage: aggregate(102) },
      },
      by_model: { group_count: 0, groups: [], other: null },
      provided_cost: {
        first_day: iso(first).slice(0, 10),
        last_day: iso(now).slice(0, 10),
        cost_microusd: 61_400_000,
        requests: 4_120,
        estimated_requests: 0,
        previous: {
          first_day: iso(first - 8 * DAY).slice(0, 10),
          last_day: iso(first - DAY).slice(0, 10),
          cost_microusd: 48_000_000,
          requests: 3_900,
        },
      },
    },
  };
}

/** The settings of a captcha whose site key is empty. */
export function captchaSettings(secretSaved: boolean) {
  const field = { category: 'Accounts', kind: 'string', default: '' };
  return {
    revision: 1,
    definitions: [
      {
        ...field,
        key: 'accounts.turnstile_site_key',
        label: 'Turnstile site key',
        secret: false,
        description: 'Public; shown to the sign-up and phone-code forms.',
      },
      {
        ...field,
        key: 'accounts.turnstile_secret_key',
        label: 'Turnstile secret key',
        secret: true,
        description: 'When empty, captcha is not checked.',
      },
    ],
    values: { 'accounts.turnstile_site_key': '', 'accounts.turnstile_secret_key': null },
    secret_configured: { 'accounts.turnstile_secret_key': secretSaved },
    setup: { required: false, groups: [], bootstrap_missing: [] },
  };
}

/** Signs in an administrator of that deployment. `over` replaces answers, by path under `/api`. */
export async function routeOverview(page: Page, over: Record<string, unknown> = {}) {
  await routeAdmin(page);
  const answers: Record<string, unknown> = { ...overviewAnswers(), ...over };
  for (const [path, json] of Object.entries(answers))
    await page.route(
      (url) => url.pathname === `/api${path}`,
      (route) => (route.request().method() === 'GET' ? route.fulfill({ json }) : route.fallback()),
    );
  await page.route('**/api/v1/admin/accounts/lookup*', (route) => {
    const asked = new URL(route.request().url()).searchParams.getAll('id');
    const accounts = NAMES.map((_, index) => overviewUser(index));
    return route.fulfill({ json: { accounts: accounts.filter(({ id }) => asked.includes(id)) } });
  });
}
