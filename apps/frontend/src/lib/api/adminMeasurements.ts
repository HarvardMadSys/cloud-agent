import { getJson, jsonRequest, requestJson, withQuery } from './request';

const RUNS = '/admin/agent/profiling-runs';
const MEASUREMENTS = '/admin/agent/measurements';
const WRITER = '/admin/agent/measurement-writer';
const CONTROL = '/admin/agent/profiling-control';

export interface ProfilingRun {
  run_id: string;
  target: Record<string, string>;
  created_at: string;
}

export interface ProfilingRunCatalogue {
  runs: ProfilingRun[];
}

export interface MeasurementSummary {
  measurement_id: string;
  interaction_id: string;
  job_id: string | null;
  thread_id: string | null;
  host_id: string | null;
  operation: string;
  request_kind: string;
  /** `server_request` or `host_startup` today; a new producer may add another. */
  coverage_scope: string;
  startup_path: string | null;
  duration_us: number;
  outcome: string;
  collection_complete: boolean;
  runtime_id: string | null;
  runtime_version: string | null;
  execution_profile: string | null;
  observed_at: string;
  received_at: string;
}

/**
 * A duration measured on another process's clock: it can overlap or outlast its parent, and is
 * never added to it.
 */
interface MeasurementChildStage {
  stage: string;
  duration_us: number;
  outcome?: string;
  source?: string;
  /** The producer stopped at its own deadline: a floor, not a duration. */
  truncated?: boolean;
}

interface MeasurementStage {
  stage: string;
  start_offset_us?: number;
  duration_us: number;
  children?: MeasurementChildStage[];
}

interface MeasurementSpan {
  span_id: string;
  name: string;
  start_offset_us: number;
  outcome: string;
  parent_span_id?: string;
  duration_us?: number;
  truncated?: boolean;
}

/** The producer's frozen record: a field it did not send is absent, not zero. */
export interface MeasurementRecord {
  coverage_scope: string;
  start_boundary?: string;
  end_boundary?: string;
  outcome: string;
  duration_us: number;
  collection_complete: boolean;
  dropped_spans?: number;
  truncated?: boolean;
  truncated_fragments?: string[];
  missing_fragments?: string[];
  missing_producers?: string[];
  failure_stage?: string;
  spans?: MeasurementSpan[];
  stages?: MeasurementStage[];
}

export interface MeasurementDetail extends MeasurementSummary {
  payload_hash: string;
  record: MeasurementRecord;
}

export interface MeasurementSummaryGroup {
  group: Record<string, string | number | null>;
  sample_count: number;
  eligible_count: number;
  /** Excluded from the distribution because collection did not close. */
  incomplete_count: number;
  /** Excluded because their outcome was not a success. */
  failed_count: number;
  /** Null when no sample was eligible. */
  p50_us: number | null;
  p95_us: number | null;
  min_us: number | null;
  max_us: number | null;
}

export interface MeasurementSummaryResponse {
  groups: MeasurementSummaryGroup[];
}

export interface MeasurementWriterStatus {
  counts: {
    rejected: number;
    conflict: number;
    dropped_full: number;
    dropped_timeout: number;
    dropped_shutdown: number;
    failed: number;
  };
}

export interface MeasurementPage {
  measurements: MeasurementSummary[];
  /** Rows on this page, not the experiment's samples. */
  count: number;
  limit: number;
  next_cursor: string | null;
  empty_reason?: string;
}

export interface MeasurementFilters {
  run_id?: string;
  operation?: string[];
  request_kind?: string[];
  coverage_scope?: string[];
  outcome?: string;
  /** `false` means partial only, and is sent. */
  collection_complete?: boolean;
  job_id?: string;
  thread_id?: string;
  /** Only `attempt.startup` records carry an attempt. */
  attempt_id?: number;
  /** Every request of one logical interaction, such as a terminal open. */
  interaction_id?: string;
  after?: string;
  limit?: number;
}

export async function listProfilingRuns(
  filters: { limit?: number } = {},
  signal?: AbortSignal,
): Promise<ProfilingRunCatalogue> {
  return getJson(withQuery(RUNS, filters), signal);
}

export async function summarizeProfilingRun(
  runId: string,
  signal?: AbortSignal,
): Promise<MeasurementSummaryResponse> {
  return getJson(`${RUNS}/${encodeURIComponent(runId)}/summary`, signal);
}

export async function listMeasurements(
  filters: MeasurementFilters,
  signal?: AbortSignal,
): Promise<MeasurementPage> {
  return getJson(withQuery(MEASUREMENTS, { ...filters }), signal);
}

export async function getMeasurement(
  measurementId: string,
  signal?: AbortSignal,
): Promise<MeasurementDetail> {
  return getJson(`${MEASUREMENTS}/${encodeURIComponent(measurementId)}`, signal);
}

export async function getMeasurementWriterStatus(
  signal?: AbortSignal,
): Promise<MeasurementWriterStatus> {
  return getJson(WRITER, signal);
}

// A write carries the revision the page showed, so that a stale command is refused, and a
// client-made request id, so that a retry is the same command.

/**
 * `unavailable`: profiling is disabled or has no control row. `unmanaged`: the deployment's
 * configuration decides. Neither is off, and neither can be switched here.
 */
export type ProfilingControlStatus = 'off' | 'on' | 'unavailable' | 'unmanaged';

export type MeasurementOperationGroup = 'sandbox_startup' | 'terminal_open' | 'file_access';

export interface ProfilingControlRun {
  run_id: string;
  operations: string[];
  target: { host?: string };
  expires_at: string | null;
  started_at: string | null;
  stopped_at: string | null;
  stop_reason: string | null;
  /** By the server's clock; a countdown uses this, never `expires_at`. */
  seconds_remaining: number;
}

export interface ProfilingControlSnapshot {
  revision: number;
  /** False when this deployment has no control state to command. */
  configured: boolean;
  status: ProfilingControlStatus;
  /** The experiment in force; a stopped one is `last_stopped_run`. */
  run: ProfilingControlRun | null;
  run_active: boolean;
  last_stopped_run: ProfilingControlRun | null;
  stored_samples: number;
  /** How long a change takes to reach every process, in the server's words. */
  sync_note: string;
  operations: {
    selectable: Record<MeasurementOperationGroup, string[]>;
  };
}

interface StartMeasurementRequest {
  request_id: string;
  expected_revision: number;
  operations: string[];
  /** Null means every host. */
  target: { host: string | null };
  /** Null collects until Disable. */
  duration_seconds: number | null;
}

interface StartMeasurementResponse {
  control: ProfilingControlSnapshot;
}

interface StopMeasurementResponse {
  control: ProfilingControlSnapshot;
}

export async function getProfilingControl(signal?: AbortSignal): Promise<ProfilingControlSnapshot> {
  return getJson(CONTROL, signal);
}

export async function startProfilingRun(
  body: StartMeasurementRequest,
  signal?: AbortSignal,
): Promise<StartMeasurementResponse> {
  return requestJson(RUNS, jsonRequest('POST', body, signal));
}

export async function stopProfilingRun(
  runId: string,
  body: { request_id: string },
  signal?: AbortSignal,
): Promise<StopMeasurementResponse> {
  return requestJson(
    `${RUNS}/${encodeURIComponent(runId)}/stop`,
    jsonRequest('POST', body, signal),
  );
}

/** The operations the checked groups stand for, each once; empty when none can be collected. */
export function measurementOperationsFor(
  groups: MeasurementOperationGroup[],
  snapshot: ProfilingControlSnapshot,
): string[] {
  return [...new Set(groups.flatMap((group) => snapshot.operations.selectable[group] ?? []))];
}
