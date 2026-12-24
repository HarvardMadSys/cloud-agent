import type { ApiSchemas } from './generated';
import { getJson, jsonRequest, requestJson, withQuery } from './request';

const RUNS = '/admin/agent/profiling-runs';
const MEASUREMENTS = '/admin/agent/measurements';
const WRITER = '/admin/agent/measurement-writer';
const CONTROL = '/admin/agent/profiling-control';

export type ProfilingRun = ApiSchemas['ProfilingRun'];

export type ProfilingRunCatalogue = ApiSchemas['ProfilingRunCatalogue'];

/** `coverage_scope` is `server_request` or `host_startup` today; a new producer may add another. */
export type MeasurementSummary = ApiSchemas['MeasurementSummary'];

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

/** The schema leaves the producer's record free-form; this is the part the page reads. */
export type MeasurementDetail = Omit<ApiSchemas['MeasurementDetail'], 'record'> & {
  record: MeasurementRecord;
};

/**
 * `incomplete_count` samples did not close collection and `failed_count` did not succeed; neither
 * is in the distribution, whose percentiles and bounds are null when no sample was eligible.
 */
export type MeasurementSummaryGroup = ApiSchemas['MeasurementSummaryGroup'];

export type MeasurementSummaryResponse = ApiSchemas['MeasurementRunSummary'];

export type MeasurementWriterStatus = ApiSchemas['MeasurementWriterStatus'];

/** `count` counts the rows on this page, not the experiment's samples. */
export type MeasurementPage = ApiSchemas['MeasurementPage'];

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
export type ProfilingControlStatus = ApiSchemas['ProfilingControlSnapshot']['status'];

export type MeasurementOperationGroup = keyof ApiSchemas['SelectableOperations'];

/** `seconds_remaining` is by the server's clock; a countdown uses it, never `expires_at`. */
export type ProfilingControlRun = ApiSchemas['ProfilingControlRun'];

/**
 * `configured` is false when this deployment has no control state to command. `run` is the
 * experiment in force; a stopped one is `last_stopped_run`.
 */
export type ProfilingControlSnapshot = ApiSchemas['ProfilingControlSnapshot'];

interface StartMeasurementRequest {
  request_id: string;
  expected_revision: number;
  operations: string[];
  /** Null means every host. */
  target: { host: string | null };
  /** Null collects until Disable. */
  duration_seconds: number | null;
}

type ProfilingCommandResponse = ApiSchemas['ProfilingCommandResponse'];

export async function getProfilingControl(signal?: AbortSignal): Promise<ProfilingControlSnapshot> {
  return getJson(CONTROL, signal);
}

export async function startProfilingRun(
  body: StartMeasurementRequest,
  signal?: AbortSignal,
): Promise<ProfilingCommandResponse> {
  return requestJson(RUNS, jsonRequest('POST', body, signal));
}

export async function stopProfilingRun(
  runId: string,
  body: { request_id: string },
  signal?: AbortSignal,
): Promise<ProfilingCommandResponse> {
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
