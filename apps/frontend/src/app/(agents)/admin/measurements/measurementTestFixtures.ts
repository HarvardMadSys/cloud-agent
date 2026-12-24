import type { AgentRunnerHost } from '@/lib/api/admin';
import type {
  MeasurementPage,
  MeasurementSummary,
  MeasurementSummaryGroup,
  MeasurementSummaryResponse,
  MeasurementWriterStatus,
  ProfilingRun,
  ProfilingRunCatalogue,
} from '@/lib/api/adminMeasurements';
import { runnerHost } from '@/test/runnerHost';

export function host(overrides: Partial<AgentRunnerHost> = {}): AgentRunnerHost {
  return runnerHost({
    host: 'host-a',
    active: true,
    first_seen_at: '2026-09-21T09:00:00Z',
    last_seen_at: '2026-09-21T10:00:00Z',
    seconds_since_seen: 2,
    slots_total: 2,
    runner_version: '1.0.0',
    last_heartbeat_at: '2026-09-21T10:00:00Z',
    sandbox_runtime: 'io.containerd.kata.v2',
    ...overrides,
  });
}

export function run(overrides: Partial<ProfilingRun> = {}): ProfilingRun {
  return {
    run_id: 'run-1',
    operations: ['files.list'],
    target: { host: 'host-a' },
    expires_at: '2026-09-17T10:30:00Z',
    config_version: 1,
    admission_instances: [],
    created_at: '2026-09-17T10:00:00Z',
    received_at: '2026-09-17T10:00:01Z',
    ...overrides,
  };
}

export function catalogue(runs: ProfilingRun[]): ProfilingRunCatalogue {
  return { runs, count: runs.length, limit: 50 };
}

export function row(overrides: Partial<MeasurementSummary> = {}): MeasurementSummary {
  return {
    measurement_id: 'msm_1',
    interaction_id: 'msm_1',
    profiling_run_id: 'run-1',
    schema_version: 3,
    owner_id: 'user-1',
    job_id: 'ajob_1',
    thread_id: 'athr_1',
    sandbox_id: 'asbx_1',
    host_id: 'host-a',
    attempt_id: null,
    lease_generation: null,
    operation: 'files.list',
    request_kind: 'files.list',
    boundary_version: 1,
    coverage_scope: 'server_request',
    producer: 'control-plane',
    producer_instance_id: 'cp-1',
    duration_us: 2500,
    outcome: 'completed',
    collection_complete: true,
    end_to_end_complete: false,
    startup_path: null,
    runtime_id: null,
    runtime_version: null,
    execution_profile: null,
    observed_at: '2026-09-17T10:00:00Z',
    received_at: '2026-09-17T10:00:01Z',
    ...overrides,
  };
}

export function group(overrides: Partial<MeasurementSummaryGroup> = {}): MeasurementSummaryGroup {
  const dimensions = {
    operation: 'files.list',
    request_kind: 'files.list',
    boundary_version: 1,
    coverage_scope: 'server_request',
    runtime_id: null,
    runtime_version: null,
    execution_profile: null,
    startup_path: null,
  };
  return {
    ...dimensions,
    group: dimensions,
    sample_count: 30,
    interaction_count: 30,
    eligible_count: 25,
    incomplete_count: 3,
    failed_count: 2,
    p50_us: 2500,
    p95_us: 9000,
    min_us: 500,
    max_us: 20000,
    ...overrides,
  };
}

export function summary(groups: MeasurementSummaryGroup[]): MeasurementSummaryResponse {
  return { run_id: 'run-1', groups };
}

export function page(overrides: Partial<MeasurementPage> = {}): MeasurementPage {
  return { measurements: [row()], count: 1, limit: 50, next_cursor: null, ...overrides };
}

export function writerStatus(
  counts: Partial<MeasurementWriterStatus['counts']> = {},
): MeasurementWriterStatus {
  return {
    scope: 'this_control_plane_process',
    running: true,
    pending: 0,
    in_flight: 0,
    queued_bytes: 0,
    counts: {
      stored: 0,
      duplicate: 0,
      rejected: 0,
      conflict: 0,
      dropped_full: 0,
      dropped_timeout: 0,
      dropped_shutdown: 0,
      failed: 0,
      reasons: {},
      ...counts,
    },
  };
}
