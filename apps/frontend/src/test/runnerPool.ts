import type { AgentRunnerHost, AgentRunnerHostPool } from '@/lib/api/admin';

/** The runner pool as the control plane sends it, with no host and nothing set. */
export function runnerPool(overrides: Partial<AgentRunnerHostPool> = {}): AgentRunnerHostPool {
  return {
    execution_profile: 'untrusted-kata-v1',
    hosts: [],
    active_host: null,
    runtime_versions: {},
    host_settings: {},
    host_setting_definitions: [],
    observed_at: null,
    ...overrides,
  };
}

/**
 * One host as the control plane sends it: enrolled, online and idle, never
 * measured, and with nothing set for it or reported by it. A test overrides
 * what it exercises.
 */
export function runnerHost(overrides: Partial<AgentRunnerHost> = {}): AgentRunnerHost {
  return {
    drain_fence_epoch: '00000000-0000-0000-0000-000000000001',
    host: 'runner-a',
    active: false,
    last_worker_id: null,
    first_seen_at: '2026-09-11T12:00:00Z',
    last_seen_at: '2026-09-11T12:00:00Z',
    seconds_since_seen: 1,
    status: 'online',
    enrolled: true,
    labels: {},
    capabilities: [],
    slots_total: 3,
    slots_used: 0,
    slots_desired: null,
    runner_version: null,
    sandbox_manager_url: null,
    last_heartbeat_at: null,
    sandbox_runtime: null,
    sandbox_image_digest: null,
    runtime_versions: null,
    runtime_versions_available: null,
    capacity_epoch: null,
    capacity: null,
    settings_desired: {},
    settings_applied: null,
    settings_local: null,
    untrusted_without_disk_quota: false,
    ...overrides,
  };
}
