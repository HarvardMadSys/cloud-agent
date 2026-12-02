import type { AgentRunnerHost } from '@/lib/api/admin';

/**
 * An online, enrolled host as the control plane sends it: unmeasured, with no
 * executor count, setting or warning of its own.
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
    launch_error: null,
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
    sandbox_archive_settings_applied_revision: null,
    untrusted_without_disk_quota: false,
    ...overrides,
  };
}
