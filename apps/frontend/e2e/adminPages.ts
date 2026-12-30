// The reads behind Admin's tables, answered with none, a few or many rows, and held until a spec
// lets each one go; and the layout shifts that follow.
import { expect, type Page } from '@playwright/test';
import { capacity, GIB, host } from '../src/app/(agents)/admin/hosts/capacityTestFixtures';
import type { AgentHostCapacityHistory } from '../src/lib/api/admin';
import { autoscalingMember, autoscalingPool } from '../src/test/autoscaling';
import { ADA, configurationOf } from '../src/test/settings';

export type Size = 'none' | 'few' | 'many';

const HOUR = 3_600_000;
const iso = (hoursAgo: number) => new Date(Date.now() - hoursAgo * HOUR).toISOString();
const rows = <T>(size: Size, few: number, many: number, row: (index: number) => T): T[] =>
  Array.from({ length: { none: 0, few, many }[size] }, (_, index) => row(index));
const pad = (index: number) => String(index).padStart(3, '0');

export function account(index: number) {
  const reviewed = { purpose: null, review_reason: null, version: 1, submitted_at: iso(600) };
  return {
    id: `01JF8Z6Q3V0R5K7N2M4P6T8${pad(index)}`,
    email: `researcher-${index}@example.test`,
    email_verified: true,
    status: 'active',
    is_admin: index === 0,
    admin_by_setting: false,
    waitlist: { ...reviewed, status: index % 7 === 1 ? 'pending' : 'approved', reviewed_at: null },
    created_at: iso(700),
    last_login_at: iso(30),
    last_active_at: iso(2),
    identity: {
      label: `researcher-${index}@example.test`,
      user_name: index % 5 === 4 ? null : `Researcher ${index}`,
      identity_verified: true,
    },
    teams: index % 3 === 0 ? [{ id: 'team-lab', name: 'Compiler lab', role: 'member' }] : [],
  };
}

const accounts = (size: Size) => {
  const total = { none: 0, few: 3, many: 132 }[size];
  const pending = { none: 0, few: 1, many: 12 }[size];
  const closed = { none: 0, few: 0, many: 5 }[size];
  return {
    accounts: rows(size, 3, 50, account),
    total,
    counts: {
      all: total,
      'admission:pending': pending,
      'admission:approved': total - pending - closed,
      'admission:revoked,status:active': 0,
      'status:suspended': 0,
      'status:deleted': closed,
    },
  };
};

const administrators = () => ({ accounts: [account(0)], total: 1, counts: {} });

const listedAdministrators = (size: Size) => ({
  accounts: size === 'many' ? [{ ...account(1), admin_by_setting: true }] : [],
  without_account: size === 'many' ? 2 : 0,
});

const usage = (runs: number) => ({
  run_count: runs,
  totals: {
    tokens_in: runs * 40_000,
    tokens_out: runs * 1_000,
    cache_read: null,
    cache_write: null,
    reasoning: null,
  },
  unknown_rows: null,
  status_counts: { available: runs, partial: 0, pending: 0, unavailable: 0 },
  active_runs: 0,
});

const auditEntry = (index: number) => ({
  id: index + 1,
  action: 'agent.local_account.suspend',
  category: 'accounts',
  kind: 'change',
  actor_id: 'admin:browser-owner',
  actor_type: 'admin',
  actor_account_id: 'browser-owner',
  actor_label: 'Browser Owner',
  actor_deleted: false,
  actor_erased: false,
  admin_ip: '203.0.113.9',
  target_user_id: `acct-${index}`,
  subject_label: `researcher-${index}@example.test`,
  subject_deleted: false,
  subject_erased: false,
  target_type: 'account',
  target_id: `acct-${index}`,
  target_label: null,
  details: null,
  success: true,
  outcome: 'applied',
  result: null,
  result_at: null,
  reason: null,
  created_at: iso(index + 1),
});

const auditLog = (size: Size) => ({
  entries: rows(size, 2, 5, auditEntry),
  next_before: null,
  write_failures: { count: 0, latest_at: null },
});

const overview = (size: Size) => ({
  generated_at: iso(0),
  pending_applications: {
    count: { none: 0, few: 1, many: 12 }[size],
    oldest_submitted_at: size === 'none' ? null : iso(240),
    names: rows(size, 1, 3, (index) => `Researcher ${index}`),
  },
  turns: { running: { none: 0, few: 1, many: 14 }[size], waiting: size === 'many' ? 3 : 0 },
  failed_turns: {
    count: { none: 0, few: 4, many: 87 }[size],
    since: iso(24),
    until: iso(0),
    most_on: size === 'none' ? null : { host: hostId(0), name: 'node-0', count: 2 },
  },
  unfinished_deletions: {
    count: { none: 0, few: 1, many: 7 }[size],
    oldest: rows(size, 1, 3, (index) => ({
      sandbox_id: `sbx_${String(index).repeat(32)}`,
      requested_at: iso(90 - index),
    })),
  },
  sensitive_events: rows(size, 2, 6, auditEntry),
});

const securityChecks = (size: Size) => {
  const passed = size === 'none' ? 'passed' : 'failed';
  return {
    generated_at: iso(0),
    checks: [
      {
        id: 'signup',
        status: passed,
        signup_open: true,
        approval: size === 'none' ? 'manual' : 'domains',
        signup_domains: 0,
        provider_approves: size !== 'none',
      },
      {
        id: 'captcha',
        status: passed,
        signup_open: true,
        configured: size === 'none',
        site_key_set: size === 'none',
      },
      {
        id: 'alert_webhook',
        status: size === 'many' ? 'warning' : 'passed',
        setting: 'alert_webhook_url',
        configured: size !== 'many',
      },
      { id: 'status_page', status: 'passed', setting: 'site.status_url', configured: true },
      {
        id: 'admin_token_use',
        status: 'passed',
        token_set: true,
        actions: 0,
        latest_at: null,
        since: iso(168),
      },
      { id: 'weak_credentials', status: 'passed', credentials: [], minimum_bytes: 32 },
    ],
  };
};

/** The last seven days by UTC day, of which the first and last are only in part. */
const week = (size: Size) => {
  const day = 24 * HOUR;
  const until = Date.now();
  const since = until - 7 * day;
  const first = Math.floor(since / day) * day;
  const at = (time: number) => new Date(time).toISOString();
  return {
    summary: usage({ none: 0, few: 9, many: 900 }[size]),
    days: Array.from({ length: 8 }, (_, index) => ({
      date: at(first + index * day).slice(0, 10),
      since: at(Math.max(since, first + index * day)),
      until: at(Math.min(until, first + (index + 1) * day)),
      usage: usage({ none: 0, few: index % 3, many: 40 + index * 21 }[size]),
    })),
    by_user: {
      group_count: { none: 0, few: 2, many: 40 }[size],
      groups: rows(size, 2, 5, (index) => ({ key: account(index).id, usage: usage(90 - index) })),
      other: null,
    },
    by_model: { group_count: 0, groups: [], other: null },
    provided_cost: {
      first_day: at(since).slice(0, 10),
      last_day: at(until).slice(0, 10),
      cost_microusd: { none: 0, few: 420_000, many: 61_400_000 }[size],
      requests: { none: 0, few: 9, many: 900 }[size],
      estimated_requests: 0,
      previous: {
        first_day: at(since - 8 * day).slice(0, 10),
        last_day: at(since - day).slice(0, 10),
        cost_microusd: 0,
        requests: 0,
      },
    },
  };
};

const hostId = (index: number) => `compute-${pad(index)}`;

export const leasePolicy = {
  enabled: false,
  renew_before_seconds: 3600,
  extend_to_horizon_seconds: 14400,
  stop_new_groups_before_seconds: 1800,
  stop_claims_before_seconds: 300,
  move_out_before_seconds: 7200,
  reason: '',
  rotation_enabled: false,
  max_node_age_seconds: 604800,
  node_types: [],
  node_type_binding: 'phystype',
};

const isOffline = (index: number) => index % 4 === 3;

/** The inventory and the pool tell the same of a host. */
const hostState = (index: number) =>
  isOffline(index)
    ? { status: 'offline', last_heartbeat_at: iso(2) }
    : { status: 'online', last_heartbeat_at: iso(0) };

const servers = (size: Size) => ({
  allocations: rows(size, 1, 8, (index) => ({
    id: `alloc-${index}`,
    name: `cloudlab-node-${index}`,
    provider_id: 'cloudlab',
    state: 'ready',
    external_id: `exp-${index}`,
    expires_at: iso(-140 - index),
    expiration_known: true,
    observed_at: iso(0),
    created_at: iso(48),
    revision: 1,
    allowed_actions: ['policy'],
    blocked_reasons: [],
    nodes: [{ id: `node-${index}`, name: `node-${index}`, hosts: [hostId(index)] }],
    management_mode: 'observe',
    policy: leasePolicy,
    rotation: { enabled: false, decide_at: null, replace_after: null, last: null },
    creation: null,
  })),
  hosts: rows(size, 1, 8, (index) => ({
    host: hostId(index),
    compute_node_id: `node-${index}`,
    allocation_id: `alloc-${index}`,
    retained_groups: index,
    running_sandboxes: Math.ceil(index / 2),
    stopped_sandboxes: Math.floor(index / 2),
    ...hostState(index),
  })),
  active_host: null,
  observed_at: iso(0),
});

const AT_MAXIMUM = {
  last_decision: {
    action: 'hold',
    code: 'at_maximum',
    message: 'Turns wait, but the pool is at its maximum number of servers (3).',
  },
};

/** Off without servers, on with a few, and at its maximum with many. */
const autoScaling = (size: Size) => ({
  ...autoscalingPool(
    { enabled: size !== 'none', max_hosts: 3 },
    { observed_at: iso(0), ...(size === 'many' ? AT_MAXIMUM : {}) },
  ),
  members: rows(size, 1, 3, (index) => autoscalingMember(`alloc-${index}`)),
});

/** The versions each server starts new tasks with. */
const VERSIONS = { 'claude-code': '2.1.0', codex: '0.150.0', kilo: '7.1.0' };

const runnerHosts = (size: Size) => ({
  hosts: rows(size, 1, 8, (index) =>
    host({
      host: hostId(index),
      ...hostState(index),
      seconds_since_seen: isOffline(index) ? 7_200 : 0,
      runtime_versions: VERSIONS,
      runtime_versions_available: Object.fromEntries(
        Object.entries(VERSIONS).map(([runtime, version]) => [runtime, [version]]),
      ),
    }),
  ),
  active_host: null,
  execution_profile: 'trusted-v1',
  host_settings: {},
  host_setting_definitions: [],
  runtime_versions: {},
  observed_at: iso(0),
});

/** Kilo Code only comes with the sandbox image, so nothing newer is ever offered. */
const upgrades = (size: Size) => ({
  runtimes: rows(size, 2, 2, (index) => {
    const runtime = ['claude-code', 'codex'][index] as 'claude-code' | 'codex';
    return {
      runtime,
      current_version: VERSIONS[runtime],
      default_version: VERSIONS[runtime],
      latest_version: ['2.1.9', VERSIONS.codex][index],
      latest_error: null,
      update_available: index === 0,
      upgrade: null,
      source: 'npm',
      publisher: null,
    };
  }),
  registry_waiting_on: [],
});

const UNMEASURED = {
  sampled_at: null,
  linux_boot_id: null,
  cpu_percent: null,
  cpu_logical_count: null,
  cpu_window_seconds: null,
  cpu_missing_reason: null,
  memory_total_bytes: null,
  memory_available_bytes: null,
  memory_used_bytes: null,
  memory_used_percent: null,
  memory_missing_reason: null,
};

/**
 * The first server's load in the last hour, one point a minute up to the reading `runnerHosts` has.
 * With few servers it is new: only 20 of the 61 minutes were measured.
 */
const capacityHistory = (size: Size): AgentHostCapacityHistory => {
  const now = capacity();
  const total = now.memory_total_bytes!;
  const until = Math.floor(Date.now() / 60_000) * 60_000;
  const points = Array.from({ length: 61 }, (_, index) => {
    const minutesAgo = 60 - index;
    const at = new Date(until - minutesAgo * 60_000).toISOString();
    if (size === 'few' && minutesAgo >= 20) return { bucket_at: at, ...UNMEASURED };
    const used = now.memory_used_bytes! - minutesAgo * 0.2 * GIB;
    return {
      bucket_at: at,
      sampled_at: at,
      linux_boot_id: now.linux_boot_id,
      cpu_percent: now.cpu_percent! + 20 * Math.sin(minutesAgo / 6),
      cpu_logical_count: now.cpu_logical_count,
      cpu_window_seconds: now.cpu_window_seconds,
      cpu_missing_reason: null,
      memory_total_bytes: total,
      memory_available_bytes: total - used,
      memory_used_bytes: used,
      memory_used_percent: (100 * used) / total,
      memory_missing_reason: null,
    };
  });
  return {
    host: hostId(0),
    capacity_epoch: 'epoch-1',
    since: points[0]!.bucket_at,
    until: points.at(-1)!.bucket_at,
    observed_at: iso(0),
    resolution_seconds: 60,
    semantics: 'sampled_observation',
    points,
  };
};

const modelStatus = (model: string, runtimes = ['claude-code', 'codex']) => ({
  model,
  status: runtimes.length ? 'ready' : 'failed',
  category: runtimes.length ? null : 'endpoint_missing',
  message: '',
  runtimes,
  paths: [],
  protocols: {},
  checked_at: iso(20),
  efforts: {},
  efforts_checked_at: null,
  agent_efforts: {},
});

/** The connections whose models the deployment provides. The last model works with no agent. */
const modelConnections = (size: Size) => ({
  connections: rows(size, 1, 6, (index) => ({
    id: `oconn_${index}`,
    name: `Provider ${index}`,
    base_url: `https://models-${index}.example.test/v1`,
    models: ['large-1', 'small-1', 'embed-1'],
    enabled: index % 3 !== 2,
    prices: {
      'large-1': {
        input_price: 3_000_000,
        output_price: 15_000_000,
        cache_read_price: 300_000,
        cache_write_price: null,
      },
    },
    model_status: [
      modelStatus('large-1'),
      modelStatus('small-1', ['codex']),
      modelStatus('embed-1', []),
    ],
    model_notes: { 'large-1': { description: 'For long work', recommended: true } },
    key_refused_at: null,
    created_at: iso(900 - index),
    updated_at: iso(20),
  })),
  relay_hosts: 1,
  feature_enabled: true,
});

/** What each connection was used for on two days. */
const modelUsage = () => ({
  rows: [2, 50].map((hoursAgo, index) => ({
    day: iso(hoursAgo).slice(0, 10),
    account_id: account(index).id,
    email: account(index).email,
    model: 'large-1',
    requests: 1_200 + index,
    cost_microusd: 24_100_000,
    input_tokens: 5_400_000,
    cache_read_tokens: 3_100_000,
    cache_write_tokens: 0,
    output_tokens: 320_000,
    estimated_requests: index,
  })),
  truncated: false,
});

const operations = (size: Size) => ({
  operations: rows(size, 1, 20, (index) => ({
    id: `op-${index}`,
    request_id: `request-${index}`,
    kind: 'inspect',
    allocation_id: `alloc-${index % 8}`,
    state: index === 0 ? 'running' : 'succeeded',
    step: 'inspect',
    message: 'Reading the server.',
    created_at: iso(index),
    updated_at: iso(index),
    allowed_actions: [],
    blocked_reasons: [],
    result: null,
  })),
});

const providers = {
  providers: [
    { id: 'cloudlab', label: 'CloudLab' },
    { id: 'existing_ssh', label: 'Existing server over SSH' },
  ].map((provider) => ({
    ...provider,
    modes: ['provision'],
    capabilities: {},
    fields: [],
    connection_fields: [],
  })),
  deployment_profiles: [],
  secret_store_configured: true,
  ssh_connection_id: null,
};

const sandbox = (index: number) => ({
  id: `sbx-${pad(index)}`,
  origin_thread_id: `thread-${index}`,
  title: `Fix the flaky scheduler test ${index}`,
  repo: 'example/cloud-agent',
  project_name: null,
  project_repositories: [],
  user_id: account(index % 9).id,
  host: hostId(index % 8),
  container_id: `c0ffee${pad(index)}`,
  container_name: `cloud-agent-sbx-${pad(index)}`,
  runtime_id: 'claude-code',
  runtime_version: '2.1.0',
  execution_profile: 'trusted-v1',
  state: 'running',
  generation: 1,
  deletion_state: 'none',
  deletion_discard: false,
  memory_limit: '8g',
  cpu_limit: '4',
  disk_limit_mib: 0,
  member_count: 1,
  active_attempt_count: index % 2,
  resource_usage: {
    source: 'docker-stats',
    scope: 'container',
    sample_id: `sample-${index}`,
    sampled_at: iso(0),
    received_at: iso(0),
    age_seconds: 4,
    stale: false,
    cpu_cores: 1.2,
    cpu_window_seconds: 15,
    memory_bytes: 2 * 1024 ** 3,
    memory_limit_bytes: 8 * 1024 ** 3,
    pids: 20,
    io_read_bytes: 1,
    io_write_bytes: 1,
    net_rx_bytes: 1,
    net_tx_bytes: 1,
    io_read_bytes_per_second: 0,
    io_write_bytes_per_second: 0,
    net_rx_bytes_per_second: 0,
    net_tx_bytes_per_second: 0,
  },
  resident_slot_capacity: 4,
  active_operation_count: 0,
  created_at: iso(5),
  last_activity_at: iso(1),
  idle_deadline: null,
  updated_at: iso(0),
  host_last_heartbeat_at: iso(0),
  host_status: 'online',
});

const sandboxes = (size: Size) => {
  const listed = rows(size, 2, 40, sandbox);
  return {
    sandboxes: listed,
    next_cursor: null,
    observed_at: iso(0),
    total_count: listed.length,
    change_cursor: null,
    mode: 'snapshot',
  };
};

const tables = (size: Size) => ({
  tables: rows(size, 2, 60, (index) => ({
    name: `agent_table_with_a_long_name_${index}`,
    columns: ['id', 'state', 'created_at'].map((name) => ({
      name,
      data_type: 'text',
      nullable: false,
    })),
    primary_key: ['id'],
  })),
});

/** Registry categories by the section that shows them, in the registry's order. */
const CATEGORIES = [
  ['Appearance', 6],
  ['Sign-in', 2],
  ['Accounts', 24],
  ['Attachments', 5],
  ['Model sign-in', 7],
  ['Bring your own subscription', 5],
  ['Source control', 9],
  ['Operations', 13],
  ['Execution', 3],
  ['Compute', 4],
  ['Agent versions', 1],
] as const;

const MAIL_SETUP = {
  key: 'sign_in',
  label: 'Account mail links',
  required: true,
  needs_setup: true,
  missing: [{ key: 'web_base_url', label: 'Web address' }],
};

export const settings = (required = false) => {
  const definitions = CATEGORIES.flatMap(([category, count]) =>
    Array.from({ length: count }, (_, index) => ({
      key: `${category.toLowerCase().replaceAll(' ', '_')}.setting_${index}`,
      label: `${category} setting ${index}`,
      description: 'What the setting changes, in one sentence that may take a second line.',
      category,
      kind: 'string',
      default: '',
      secret: false,
    })),
  );
  return {
    revision: 1,
    definitions,
    values: Object.fromEntries(definitions.map(({ key }) => [key, ''])),
    secret_configured: {},
    setup: { required, groups: required ? [MAIL_SETUP] : [], bootstrap_missing: [] },
  };
};

const adminTokens = (size: Size) => ({
  tokens: rows(size, 2, 9, (index) => ({
    id: `atk_${index}`,
    name: `token-${index}`,
    purpose: 'Reads the server pool for a dashboard.',
    scope: ['read', 'deploy', 'servers'][index % 3],
    owner: { account_id: account(0).id, label: 'Researcher 0', deleted: false },
    created_at: iso(900 - index),
    created_by: `admin:${account(0).id}`,
    expires_at: iso(-2_000),
    revoked_at: null,
    revoked_by: null,
    last_used_at: index % 2 ? null : iso(5),
    last_used_ip: null,
    state: index === 1 ? 'owner_not_admin' : 'active',
  })),
  default_expiry_days: 90,
  max_expiry_days: 365,
});

/** When accounts were made administrators, as Security asks for it. */
const grants = (size: Size) => ({
  entries: rows(size, 1, 1, () => ({
    ...auditEntry(0),
    action: 'agent.local_account.grant_admin',
    target_id: account(0).id,
  })),
  next_before: null,
  write_failures: { count: 0, latest_at: null },
});

const RECENT = { none: 0, few: 2, many: 6 };

const recentSaves = (size: Size) => ({
  changes: Array.from({ length: RECENT[size] }, (_, index) => ({
    id: 90 - index,
    document: 'application',
    host: null,
    revision: 90 - index,
    by: ADA,
    at: '2026-12-10T12:00:00Z',
    note: null,
    key: 'site.app_name',
    secret: false,
    previous: `Agent ${index}`,
    value: 'Agent',
    final: null,
    previous_cut: null,
    value_final: null,
    value_cut: null,
    origin: 'save',
    in_use: null,
  })),
  next_before: null,
});

const ADMIN = '**/api/admin/agent';

/** Every read of the console, by the name a spec holds it under. */
const READS = {
  settings: [`${ADMIN}/settings`, () => settings()],
  queue: [`${ADMIN}/queue-status`, () => ({ alarm: '', queue: {} })],
  accounts: ['**/api/v1/admin/accounts?*', accounts],
  administrators: ['**/api/v1/admin/accounts?*admin=true*', administrators],
  listed: ['**/api/v1/admin/accounts/listed-administrators', listedAdministrators],
  /** Whom the search of the console finds. */
  found: [
    '**/api/v1/admin/accounts/lookup?q=*',
    (size: Size) => ({ accounts: accounts(size).accounts.slice(0, 6) }),
  ],
  overview: [`${ADMIN}/overview`, overview],
  week: [`${ADMIN}/usage?*`, week],
  audit: [`${ADMIN}/audit-log*`, auditLog],
  security: [`${ADMIN}/overview/security-checks`, securityChecks],
  servers: [`${ADMIN}/servers`, servers],
  hosts: [`${ADMIN}/runner-hosts`, runnerHosts],
  upgrades: [`${ADMIN}/runtime-upgrades`, upgrades],
  capacityHistory: [`${ADMIN}/runner-hosts/*/capacity-history?*`, capacityHistory],
  modelConnections: [`${ADMIN}/operator-model-connections`, modelConnections],
  modelUsage: [`${ADMIN}/operator-model-connections/*/usage?*`, modelUsage],
  providers: [`${ADMIN}/compute-providers`, () => providers],
  connections: [`${ADMIN}/compute-connections`, () => ({ connections: [] })],
  operations: [`${ADMIN}/compute-operations`, operations],
  autoScaling: [`${ADMIN}/compute-autoscaling/cloudlab`, autoScaling],
  sandboxes: [`${ADMIN}/sandboxes?*`, sandboxes],
  tables: [`${ADMIN}/database/tables`, tables],
  pgAdmin: [
    `${ADMIN}/database-tools`,
    () => ({ enabled: true, available: true, url: 'https://pgadmin.example.test' }),
  ],
  backup: [`${ADMIN}/database-backup`, () => ({ enabled: true, available: true })],
  grants: [`${ADMIN}/audit-log?*action=*_admin*`, grants],
  tokens: [`${ADMIN}/admin-tokens`, adminTokens],
  configuration: [`${ADMIN}/configuration`, () => configurationOf()],
  recentSaves: [`${ADMIN}/configuration/history?*`, recentSaves],
} satisfies Record<string, [string, (size: Size) => unknown]>;

export type Read = keyof typeof READS;

/** What a read answers with, for a deployment of that size. */
export const answerTo = (read: Read, size: Size): unknown => READS[read][1](size);

/** The reads each page makes, besides the console's own two. */
export const PAGES = {
  '/admin': [
    'overview',
    'security',
    'servers',
    'hosts',
    'operations',
    'connections',
    'autoScaling',
    'audit',
    'sandboxes',
    'week',
    'configuration',
  ],
  '/admin/users': ['accounts'],
  '/admin/servers': [
    'providers',
    'connections',
    'servers',
    'operations',
    'hosts',
    'overview',
    'sandboxes',
    'autoScaling',
  ],
  '/admin/servers/alloc-0': [
    'providers',
    'connections',
    'servers',
    'operations',
    'hosts',
    'capacityHistory',
  ],
  '/admin/sandboxes': ['overview', 'sandboxes', 'servers'],
  '/admin/agents': ['hosts', 'upgrades'],
  '/admin/models': ['modelConnections', 'modelUsage'],
  '/admin/security': ['security', 'administrators', 'listed', 'grants', 'tokens'],
  '/admin/database': ['tables', 'pgAdmin', 'backup'],
  '/admin/settings': ['hosts', 'servers', 'configuration', 'recentSaves', 'autoScaling'],
  '/admin/settings/general': ['hosts', 'servers', 'configuration'],
} satisfies Record<string, Read[]>;

export type AdminPath = keyof typeof PAGES;

export const readsOf = (path: AdminPath): Read[] => ['queue', 'settings', ...PAGES[path]];

/**
 * Signs in an administrator whose every read waits for `answer`. `replies` replace what a read
 * answers with.
 */
export async function heldAdministrator(
  page: Page,
  size: Size,
  replies: Partial<Record<Read, unknown>> = {},
) {
  for (const pattern of ['**/api/admin/**', '**/api/v1/admin/**'])
    await page.route(pattern, (route) =>
      route.fulfill({ status: 503, json: { detail: 'Not part of this test' } }),
    );
  await page.route('**/api/v1/session/me', (route) =>
    route.fulfill({
      json: {
        id: 'browser-owner',
        agent_access: { allowed: true, permissions: ['agent.use', 'agent.admin'] },
      },
    }),
  );
  await page.route('**/api/v1/admin/accounts/*', (route) => {
    const id = new URL(route.request().url()).pathname.split('/').at(-1)!;
    return route.fulfill({ json: account(Number(id.slice(-3)) || 0) });
  });
  const gates = new Map<Read, () => void>();
  const held = new Map<Read, Promise<void>[]>();
  for (const read of Object.keys(READS) as Read[]) {
    const [url, reply] = READS[read];
    const open = new Promise<void>((resolve) => gates.set(read, resolve));
    held.set(read, []);
    await page.route(url, (route) => {
      const answered = open.then(() =>
        route.fulfill({ json: read in replies ? replies[read] : reply(size) }),
      );
      held.get(read)!.push(answered);
      return answered;
    });
  }
  return {
    /** Lets the read answer, now and from now on, and waits until what was asked has its answer. */
    async answer(read: Read) {
      gates.get(read)!();
      await Promise.all(held.get(read)!);
    },
  };
}

const COMPUTE_DEFAULTS = {
  cloudlab: {
    project: 'example-lab',
    duration: 24,
    node_types: ['xl170'],
    profile_project: 'example-lab',
    profile_name: 'agent-server',
    node_type_binding: 'phystype',
    ssh_username: 'operator',
  },
  chameleon: {
    duration: 72,
    node_types: ['compute_zen3'],
    image: 'CC-Ubuntu24.04',
    flavor: 'baremetal',
    network: 'sharednet1',
    public_network: 'public',
    ssh_username: 'cc',
  },
};

/** Answers what new servers start from, after `heldAdministrator`, which refuses to say it. */
export async function computeDefaults(page: Page) {
  for (const [provider, defaults] of Object.entries(COMPUTE_DEFAULTS))
    await page.route(`${ADMIN}/compute-defaults/${provider}`, (route) =>
      route.fulfill({ json: { defaults } }),
    );
}

export interface Shift {
  value: number;
  /** What the spec had last let happen. */
  after: string;
  moved: string[];
}

declare global {
  interface Window {
    layoutShifts: Shift[];
    layoutStep: string;
  }
}

/** Records every layout shift from the page's first paint, and which elements moved. */
export async function watchShifts(page: Page) {
  await page.addInitScript(() => {
    window.layoutShifts = [];
    window.layoutStep = 'open';
    type Entry = PerformanceEntry & {
      value: number;
      sources: { node: Node | null; previousRect: DOMRect; currentRect: DOMRect }[];
    };
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries() as Entry[])
        window.layoutShifts.push({
          value: entry.value,
          after: window.layoutStep,
          moved: entry.sources.map(({ node, previousRect: from, currentRect: to }) => {
            const element = node instanceof Element ? node : node?.parentElement;
            const text = (node?.textContent ?? '').trim().slice(0, 40);
            return `${element?.tagName ?? 'removed'} "${text}" ${[from.x, from.y].map(Math.round)} -> ${[to.x, to.y].map(Math.round)}`;
          }),
        });
    }).observe({ type: 'layout-shift', buffered: true });
  });
}

/** Nothing has moved since then, with what did in the message. */
export async function expectStill(page: Page) {
  const shifts = await page.evaluate(() => window.layoutShifts);
  const total = shifts.reduce((sum, { value }) => sum + value, 0);
  expect(total, JSON.stringify(shifts, null, 1)).toBeLessThan(0.01);
}

/** Names the step the shifts after it are filed under, once what came before is painted. */
export async function step(page: Page, name: string) {
  await page.evaluate(async (next) => {
    for (let frame = 0; frame < 3; frame += 1) await new Promise(requestAnimationFrame);
    window.layoutStep = next;
  }, name);
}
