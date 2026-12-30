// Fixtures shared by the tests of the Servers pages: the pool of hosts, one of them with its load
// and its load over time, and the inventory that names their servers. A test that answers with them
// mocks `@/lib/api/admin` and `@/lib/api/compute` with `{ spy: true }`.

import { vi } from 'vitest';

import * as admin from '@/lib/api/admin';
import type { AgentRunnerHostPool } from '@/lib/api/admin';
import * as compute from '@/lib/api/compute';
import type { ComputeAllocation, ComputeServerSnapshot } from '@/lib/api/compute';
import { allocationFields, nodeAddress, renewalPolicy, serverHost } from '@/test/compute';

import { GIB } from '../hosts/capacityTestFixtures';

export const RUNNER_A_EPOCH = '11111111-1111-4111-8111-111111111111';

export function inventory(over: Record<string, unknown> = {}) {
  return {
    namespace: 'example-agent-kata',
    status: 'available',
    running: 3,
    stopped: 7,
    other_states: { created: 0, paused: 0, restarting: 0, removing: 0, dead: 0 },
    reason: null,
    duplicate_sandbox_id: false,
    ...over,
  };
}

export function capacity(over: Record<string, unknown> = {}) {
  return {
    schema_version: 1,
    source: 'linux_host_proc_and_docker_list',
    sample_id: 'sample-1',
    linux_boot_id: 'boot-a',
    cpu_percent: 37.24,
    cpu_logical_count: 32,
    cpu_window_seconds: 30,
    cpu_missing_reason: null,
    memory_total_bytes: 128 * GIB,
    memory_available_bytes: 86 * GIB,
    memory_used_bytes: 42 * GIB,
    memory_used_percent: 32.8,
    memory_missing_reason: null,
    // A measured storage block, so the Storage column has something to render
    // in the fixtures that do not override it. The byte figures are consistent
    // the way the control plane derives them: used = total - free, and the
    // percentage is used / (used + available).
    storage_total_bytes: 1000 * GIB,
    storage_free_bytes: 665 * GIB,
    storage_available_bytes: 650 * GIB,
    storage_used_bytes: 335 * GIB,
    storage_used_percent: 100 * (335 / (335 + 650)),
    storage_source: 'linux_overlay_root_statvfs',
    storage_target: '/mnt/agent-docker',
    storage_missing_reason: null,
    inventory: inventory(),
    received_at: '2026-09-11T12:34:31Z',
    sampled_at: '2026-09-11T12:34:01Z',
    sample_age_seconds: 12,
    freshness: 'fresh',
    ...over,
  };
}

/** When the control plane answered both reads. */
export const OBSERVED_AT = '2026-09-11T12:34:31Z';

/** So long before `OBSERVED_AT`. */
export const before = (seconds: number) =>
  new Date(Date.parse(OBSERVED_AT) - seconds * 1000).toISOString();

/** A host that reported `seconds_since_seen` before it was read. */
export function host(over: Partial<Record<string, unknown>> = {}) {
  const heard = before(Number(over.seconds_since_seen ?? 12));
  return {
    host: 'runner-a',
    active: false,
    first_seen_at: '2026-08-01T00:00:00Z',
    last_seen_at: heard,
    seconds_since_seen: 12,
    status: 'online',
    enrolled: true,
    labels: {},
    capabilities: ['kata'],
    slots_total: 4,
    slots_used: 0,
    slots_desired: null,
    settings_desired: {},
    launch_error: '',
    runner_version: '1.2.3',
    sandbox_manager_url: 'http://runner-a:8092',
    last_heartbeat_at: heard,
    sandbox_runtime: 'io.containerd.kata.v2',
    sandbox_image_digest: 'cloud-agent-job@sha256:abcdef0123456789',
    runtime_versions: { 'claude-code': '2.1.220' },
    runtime_versions_available: { 'claude-code': ['2.1.220', '2.1.235'] },
    capacity_epoch: RUNNER_A_EPOCH,
    capacity: null,
    ...over,
  };
}

export function pool(
  hosts: unknown[],
  active: string | null = null,
  runtimeVersions: Record<string, string> = {},
): AgentRunnerHostPool {
  return {
    host_settings_revision: 0,
    hosts: hosts as AgentRunnerHostPool['hosts'],
    active_host: active,
    runtime_versions: runtimeVersions,
    execution_profile: 'untrusted-kata-v1',
    observed_at: OBSERVED_AT,
    host_settings: {},
    host_setting_definitions: [],
  };
}

const at = (minute: number): string =>
  new Date(Date.UTC(2026, 8, 11, 12, minute, 30)).toISOString();

export function historyPoint(
  minute: number,
  cpu: number | null,
  over: Record<string, unknown> = {},
) {
  return {
    bucket_at: new Date(Date.UTC(2026, 8, 11, 12, minute, 0)).toISOString(),
    sampled_at: cpu === null ? null : at(minute),
    linux_boot_id: 'boot-a',
    cpu_percent: cpu,
    cpu_logical_count: 32,
    cpu_window_seconds: 30,
    cpu_missing_reason: null,
    memory_total_bytes: 128 * GIB,
    memory_available_bytes: 86 * GIB,
    memory_used_bytes: 42 * GIB,
    memory_used_percent: cpu === null ? null : 32.8,
    memory_missing_reason: null,
    ...over,
  };
}

export function history(over: Record<string, unknown> = {}) {
  return {
    host: 'runner-a',
    capacity_epoch: RUNNER_A_EPOCH,
    since: new Date(Date.UTC(2026, 8, 11, 12, 0, 0)).toISOString(),
    until: new Date(Date.UTC(2026, 8, 11, 12, 5, 0)).toISOString(),
    observed_at: new Date(Date.UTC(2026, 8, 11, 12, 5, 40)).toISOString(),
    resolution_seconds: 60,
    semantics: 'sampled_observation',
    points: [0, 1, 2, 3, 4, 5].map((minute) => historyPoint(minute, 10 + minute * 10)),
    ...over,
  };
}

/** jsdom's `document.hidden` is read-only; the pages read it every poll. */
export function setDocumentHidden(hidden: boolean): void {
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
}

/** A deployment that manages no server: each host of the pool is one added by hand. */
export function snapshot(over: Partial<ComputeServerSnapshot> = {}): ComputeServerSnapshot {
  return {
    allocations: [],
    hosts: [],
    active_host: null,
    observed_at: OBSERVED_AT,
    ...over,
  };
}

/** A server the control plane manages, on the host `runner-a`. */
export function managed(over: Partial<ComputeAllocation> = {}): ComputeAllocation {
  return {
    ...allocationFields,
    id: 'resource-a',
    name: 'CloudLab experiment',
    provider_id: 'cloudlab',
    connection_id: 'cloudlab-account',
    ssh_connection_id: 'ssh-account',
    state: 'ready',
    external_id: 'experiment-a',
    expires_at: '2026-10-05T08:00:00Z',
    expiration_known: true,
    observed_at: '2026-10-04T08:00:00Z',
    revision: 2,
    allowed_actions: ['policy', 'extend', 'retire'],
    blocked_reasons: [],
    nodes: [{ ...nodeAddress, id: 'node-a', name: 'node 1', hosts: ['runner-a'] }],
    policy: renewalPolicy(),
    ...over,
  };
}

type Call = ReturnType<typeof vi.fn>;
const call = (fn: unknown) => fn as Call;

/** What the pages ask about hosts, and do to them. */
export const mocked = {
  list: call(admin.getAgentRunnerHosts),
  history: call(admin.getAgentRunnerHostCapacityHistory),
  audit: call(admin.listAdminAuditLog),
  pin: call(admin.setActiveAgentRunnerHost),
  drain: call(admin.drainAgentRunnerHost),
  undrain: call(admin.undrainAgentRunnerHost),
  forget: call(admin.forgetAgentRunnerHost),
  remove: call(admin.removeAgentRunnerHost),
  slots: call(admin.setAgentRunnerHostSlots),
  serverSettings: call(admin.setAgentRunnerHostSettings),
};

/** Reads `answer` as the pool from now on, on the servers the inventory then lists the same of. */
export function answerPool(
  answer: AgentRunnerHostPool,
  allocations: ComputeAllocation[] = [],
): void {
  mocked.list.mockResolvedValue(answer);
  const owner = (name: string) =>
    allocations.find((item) => item.nodes.some((node) => node.hosts.includes(name)));
  vi.mocked(compute.getComputeServers).mockResolvedValue(
    snapshot({
      allocations,
      hosts: answer.hosts.map(
        ({ host: name, status, drain_fence_active, removal_pending, last_heartbeat_at }) =>
          serverHost(name, status, {
            allocation_id: owner(name)?.id ?? null,
            drain_fence_active: Boolean(drain_fence_active),
            removal_pending: Boolean(removal_pending),
            last_heartbeat_at,
          }),
      ),
    }),
  );
}

/** A deployment with one host, whose changes a test answers itself. */
export function resetCalls(): void {
  Object.values(mocked).forEach((mock) =>
    mock.mockReset().mockRejectedValue(new Error('This test answers no such request')),
  );
  mocked.history.mockResolvedValue(history());
  mocked.audit.mockResolvedValue({
    entries: [],
    next_before: null,
    write_failures: { count: 0, latest_at: null },
  });
  vi.mocked(compute.getComputeProviders).mockResolvedValue({
    revision: 0,
    secret_store_configured: true,
    ssh_connection_id: null,
    deployment_profiles: [],
    providers: [],
  });
  vi.mocked(compute.getComputeConnections).mockResolvedValue({ connections: [] });
  vi.mocked(compute.getComputeOperations).mockResolvedValue({ operations: [] });
  vi.mocked(compute.getRetirementImpact).mockResolvedValue({
    allocation_id: 'resource-a',
    revision: 2,
    nodes: [],
    hosts: [],
    active_attempts: 0,
    retained_groups: 0,
    global_active_host: null,
    allowed_actions: ['retire'],
    blocked_reasons: [],
  });
  answerPool(pool([host()]));
}
