import type { AgentRunnerHost } from '@/lib/api/admin';
import type {
  MeasurementPage,
  MeasurementSummary,
  MeasurementSummaryGroup,
  ProfilingRun,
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
    target: { host: 'host-a' },
    created_at: '2026-09-17T10:00:00Z',
    ...overrides,
  };
}

export function row(overrides: Partial<MeasurementSummary> = {}): MeasurementSummary {
  return {
    measurement_id: 'msm_1',
    interaction_id: 'msm_1',
    job_id: 'ajob_1',
    thread_id: 'athr_1',
    host_id: 'host-a',
    operation: 'files.list',
    request_kind: 'files.list',
    coverage_scope: 'server_request',
    duration_us: 2500,
    outcome: 'completed',
    collection_complete: true,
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
  return {
    group: {
      operation: 'files.list',
      request_kind: 'files.list',
      boundary_version: 1,
      coverage_scope: 'server_request',
      startup_path: null,
      runtime_id: null,
      runtime_version: null,
      execution_profile: null,
    },
    sample_count: 30,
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

export function page(overrides: Partial<MeasurementPage> = {}): MeasurementPage {
  return { measurements: [row()], count: 1, limit: 50, next_cursor: null, ...overrides };
}
