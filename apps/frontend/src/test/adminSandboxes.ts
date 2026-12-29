import type {
  AdminSandbox,
  AdminSandboxDetail,
  AdminSandboxResourceUsage,
} from '@/lib/api/adminSandboxes';

export const SANDBOX_DEFAULTS = {
  generation: 1,
  deletion_state: 'none',
  deletion_discard: false,
  disk_limit_mib: 0,
  resident_slot_capacity: 8,
  active_operation_count: 0,
  physical_host: null,
  stop_requested_at: null,
  archived_at: null,
  deletion_requested_at: null,
  deletion_request_id: null,
  deletion_archive_key: null,
  deletion_archive_version_id: null,
  deletion_sha256: null,
  deletion_size_bytes: null,
  deleted_at: null,
  deletion_error: null,
  deletion_retry_exhausted_at: null,
  resource_usage: null,
  restorable: false,
  awaited: null,
  terminal_count: null,
  terminal_count_observed_at: null,
  host_status: null,
  last_incident: null,
  last_incident_at: null,
  restore_failures: 0,
} satisfies Partial<AdminSandbox>;

/** When the answers below were given, by the server's clock. */
export const SANDBOX_OBSERVED_AT = '2026-10-10T10:00:00Z';

/** A running, idle sandbox, titled after its ID, that everything may be done with. */
export function adminSandbox(id: string, overrides: Partial<AdminSandbox> = {}): AdminSandbox {
  const at = SANDBOX_OBSERVED_AT;
  return {
    ...SANDBOX_DEFAULTS,
    id,
    origin_thread_id: `thread-${id}`,
    title: `Task ${id}`,
    user_id: 'owner-one',
    repo: 'org/repo',
    project_name: null,
    project_repositories: [],
    host: 'host-one',
    state: 'running',
    container_id: `container-${id}`,
    container_name: `name-${id}`,
    generation: 4,
    runtime_id: 'codex',
    runtime_version: '1.2.3',
    execution_profile: 'trusted-v1',
    memory_limit: '4g',
    cpu_limit: '2',
    member_count: 2,
    active_attempt_count: 0,
    terminal_count: 0,
    terminal_count_observed_at: at,
    created_at: '2026-10-10T09:00:00Z',
    last_activity_at: '2026-10-10T09:59:00Z',
    idle_deadline: null,
    updated_at: at,
    host_last_heartbeat_at: at,
    ...overrides,
  };
}

export function adminSandboxDetail(
  id: string,
  overrides: Partial<AdminSandbox> = {},
): AdminSandboxDetail {
  return {
    observed_at: SANDBOX_OBSERVED_AT,
    sandbox: adminSandbox(id, overrides),
    members: [],
    deletion_attempts: [],
    latest_checkpoint: null,
    terminal_activity_error: null,
  };
}

/** A fresh reading: a quarter of a core and 1 MiB of 4 GiB. */
export function adminSandboxUsage(
  overrides: Partial<AdminSandboxResourceUsage> = {},
): AdminSandboxResourceUsage {
  return {
    source: 'docker-stats',
    scope: 'container',
    sample_id: 'sample-one',
    sampled_at: '2026-10-10T09:59:55Z',
    received_at: SANDBOX_OBSERVED_AT,
    age_seconds: 5,
    stale: false,
    cpu_cores: 0.25,
    cpu_window_seconds: 30,
    memory_bytes: 1024 ** 2,
    memory_limit_bytes: 4 * 1024 ** 3,
    pids: 2,
    io_read_bytes: 0,
    io_write_bytes: 1024,
    net_rx_bytes: 2048,
    net_tx_bytes: 4096,
    io_read_bytes_per_second: 0,
    io_write_bytes_per_second: 1,
    net_rx_bytes_per_second: 2,
    net_tx_bytes_per_second: 4,
    ...overrides,
  };
}
