import { jsonRequest, requestJson } from '../request';

/** The control plane's bound for one request. */
export const AGENT_TRAJECTORY_TIMING_BATCH_SIZE = 100;

export interface ToolCallResourcesApi {
  call_seq: number;
  tool_use_id: string;
  tool_name: string;
  /** `exact`: the sandbox's own hooks. `message`: bracketed from outside. */
  timing_source: string;
  duration_ms: number | null;
  /** Always 0 for shared members. */
  sample_count: number;
  /** Calls that shared these readings, this one included. */
  overlap_n: number;
  measured_span_ms: number | null;
  cpu_usec_exclusive: number | null;
  cpu_usec_shared: number | null;
  mem_peak_exclusive_bytes: number | null;
  mem_peak_shared_bytes: number | null;
  /** Guest-kernel process starts plausibly belonging to this call. */
  process_count?: number;
  /**
   * From exit-time accounting of the processes this call alone started; null where none exited or
   * the kernel does not account it.
   */
  process_cpu_usec?: number | null;
  process_mem_peak_bytes?: number | null;
  process_io_read_bytes?: number | null;
  process_io_write_bytes?: number | null;
  /** A process this call may own was left out, so the numbers are floors. */
  process_resources_partial?: boolean;
}

export interface ProcessObservationApi {
  process_seq: number;
  uid: number;
  pid: number;
  tgid: number;
  ppid: number | null;
  comm: string;
  executable: string | null;
  started_offset_ms: number;
  duration_ms: number | null;
  exit_code: number | null;
  observed_fork: boolean;
  observed_exec: boolean;
  observed_exit: boolean;
  tool_call_seqs: number[];
  /** Of the process group; null until it exited. */
  cpu_usec?: number | null;
  mem_peak_bytes?: number | null;
  io_read_bytes?: number | null;
  io_write_bytes?: number | null;
  io_rchar_bytes?: number | null;
  io_wchar_bytes?: number | null;
}

export interface AttemptResourcesApi {
  cpu_usec: number | null;
  mem_peak_bytes: number | null;
  mem_avg_bytes: number | null;
  io_read_bytes: number | null;
  io_write_bytes: number | null;
  net_rx_bytes: number | null;
  net_tx_bytes: number | null;
  sample_count: number;
  /** Fraction of the attempt window sampled, 0..1. */
  coverage: number;
  sampler_version: string | null;
  /** Union of the turn's tool windows, never their sum. */
  tool_time_ms?: number | null;
  tool_calls?: ToolCallResourcesApi[];
  tool_calls_truncated?: boolean;
  process_observer?: string | null;
  process_observation_complete?: boolean;
  process_events_lost?: number;
  processes_truncated?: boolean;
  processes?: ProcessObservationApi[];
  turn_summary?: TurnResourceSummaryApi | null;
}

/** `partial`: a measured lower bound. `unavailable`: no number at all. */
export type ResourceMetricStatus = 'available' | 'partial' | 'unavailable';

/**
 * Mirrors the control plane's enum: each code maps to one fixed sentence, so that no UID, lease
 * token, kernel field or exception text can reach a page.
 */
export type TurnResourceReasonCode =
  | 'missing_thread_baseline'
  | 'counter_regressed'
  | 'thread_identity_conflict'
  | 'observer_restarted'
  | 'ring_loss'
  | 'filesystem_attribution_unverified'
  | 'pss_unreadable'
  | 'address_space_share_unverified'
  | 'sampling_over_budget'
  | 'window_prefix_retained'
  | 'observer_unavailable'
  | 'not_a_kata_guest'
  | 'source_mismatch';

export type TurnResourceState = 'collecting' | 'final';

/** On the guest's monotonic clock. */
export interface TurnResourceWindowApi {
  duration_ms: number;
  /** Below `duration_ms` this is a prefix, never filled in. */
  observed_through_ms: number;
  open_scan_ms: number;
  close_scan_ms: number;
}

/** Scheduler time: with several cores `usec` may exceed the wall-clock duration. */
export interface TurnCpuResourcesApi {
  status: ResourceMetricStatus;
  method: 'live_and_exit_task_counters';
  usec: number | null;
  /** Null when the sandbox has no CPU quota or it could not be read. */
  capacity_cores: number | null;
  reason_codes: TurnResourceReasonCode[];
}

/**
 * Sampled peak of proportional resident memory (PSS); it leaves out the VM kernel, unmapped page
 * cache and host services.
 */
export interface TurnMemoryResourcesApi {
  status: ResourceMetricStatus;
  method: 'sampled_member_pss';
  peak_bytes: number | null;
  sample_interval_ms: number;
  valid_samples: number;
  expected_samples: number;
  max_gap_ms: number;
  reason_codes: TurnResourceReasonCode[];
}

/** I/O charged to the member's own tasks, not what the host disk did. */
export interface TurnStorageIoResourcesApi {
  status: ResourceMetricStatus;
  method: 'task_io_accounting';
  read_bytes: number | null;
  write_bytes: number | null;
  reason_codes: TurnResourceReasonCode[];
}

/** Derived: a `collecting` snapshot of an attempt that has ended reads as `interrupted`. */
export interface TurnResourceSummaryApi {
  window: TurnResourceWindowApi;
  measurement_id: string;
  state: TurnResourceState | 'interrupted';
  source: string;
  received_at: string | null;
  cpu: TurnCpuResourcesApi;
  memory: TurnMemoryResourcesApi;
  storage_io: TurnStorageIoResourcesApi;
  /** Set only at run level; when it differs from the total, the numbers are not the run's total. */
  attempts_measured?: number;
  attempts_total?: number;
}

export interface ResourceMetricBriefApi {
  status: ResourceMetricStatus;
  reason_codes: TurnResourceReasonCode[];
}

/**
 * `source_mismatch`: the run's attempts were measured by different capabilities, which are never
 * summed.
 */
export interface RunResourceSummaryApi {
  cpu_usec: number | null;
  memory_peak_bytes: number | null;
  state: TurnResourceState | 'interrupted';
  observed_through_ms: number | null;
  cpu: ResourceMetricBriefApi;
  memory: ResourceMetricBriefApi;
  storage_io: ResourceMetricBriefApi;
  /** Attempts the numbers cover, out of the run's. */
  attempts_measured: number;
  attempts_total: number;
}

export interface AgentAttemptSummaryApi {
  attempt_id: number;
  attempt_no: number;
  continuity_mode: 'hot' | 'warm_native' | null;
  context_status: 'new' | 'live' | 'restored' | 'lost' | null;
  /** When a host claimed the turn, before its container was started. */
  started_at?: string | null;
  duration_ms: number | null;
}

export interface AgentAttemptTelemetryApi extends AgentAttemptSummaryApi {
  resources: AttemptResourcesApi | null;
}

export interface AgentTrajectoryAttemptTimingApi extends AgentAttemptSummaryApi {
  tool_time_ms: number | null;
  tool_calls_truncated: boolean;
  tool_timing_exact: boolean;
}

export interface AgentTrajectoryJobTimingApi {
  job_id: string;
  attempts: AgentTrajectoryAttemptTimingApi[];
}

export interface AgentTrajectoryTimingResponseApi {
  jobs: AgentTrajectoryJobTimingApi[];
}

export async function getAgentTrajectoryTimings(
  jobIds: string[],
  signal?: AbortSignal,
): Promise<AgentTrajectoryTimingResponseApi> {
  return requestJson(
    '/v1/agent/jobs/trajectory-telemetry',
    jsonRequest('POST', { job_ids: jobIds }, signal),
  );
}

export async function getAgentAttemptTelemetry(
  jobId: string,
  attemptId: number,
  signal?: AbortSignal,
): Promise<AgentAttemptTelemetryApi> {
  return requestJson(
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/attempts/${attemptId}/telemetry`,
    { signal },
  );
}
