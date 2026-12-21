import type {
  AgentAttemptTelemetryApi,
  AgentJobApiState,
  AgentJobUsageApi,
  RunResourceSummaryApi,
} from './agents';
import { getJson } from './request';

// The admin Runs surface reads the same resource shapes the owner-facing
// telemetry endpoint returns, so they are defined once beside
// `AttemptResourcesApi` and re-exported here for the admin page and its
// presentation module.
export type {
  ResourceMetricBriefApi,
  ResourceMetricStatus,
  RunResourceSummaryApi,
  TurnCpuResourcesApi,
  TurnMemoryResourcesApi,
  TurnResourceReasonCode,
  TurnResourceState,
  TurnResourceSummaryApi,
  TurnResourceWindowApi,
  TurnStorageIoResourcesApi,
} from './agents';

const RUNS = '/admin/agent/runs';

/** Metadata only: never the turn's prompt, result or raw error. */
export interface AdminRun {
  id: string;
  title: string | null;
  thread_id: string | null;
  turn_no: number;
  user_id: string;
  /** Null for a temporary workspace. */
  repo: string | null;
  runtime: string;
  model: string;
  reasoning_effort: string | null;
  execution_profile: string;
  state: AgentJobApiState;
  created_at: string;
  updated_at: string;
  hosts: string[];
  /** Each distinct physical host's label, or its runner ID where it reported none. */
  physical_hosts: string[];
  tool_calls: number;
  /**
   * Compact whole-turn member execution window, or null when no attempt of
   * this run has one: "not collected", never zero.
   */
  resource_summary: RunResourceSummaryApi | null;
}

export interface AdminRunFilters {
  since?: string;
  until?: string;
  user_id?: string;
  state?: AgentJobApiState;
  runtime?: string;
  model?: string;
  host?: string;
  repo?: string;
  cursor?: string;
  limit?: number;
}

export interface AdminRunsPage {
  runs: AdminRun[];
  next_cursor: string | null;
  since: string;
  until: string;
}

export interface AdminAttempt {
  attempt_id: number;
  attempt_no: number;
  host: string | null;
  /** The host's server name as the Servers page shows it, else its ID. */
  physical_host?: string | null;
  status: string;
  started_at: string;
  finished_at: string | null;
}

/** Estimates from recorded activity, aggregated across this run's executions. */
export interface AdminSessionStatistics {
  model_seconds: number | null;
  tool_seconds: number | null;
  /** Turn start to first recorded output event, startup included; not TTFT. */
  first_output_seconds: number | null;
  output_tokens_per_second: number | null;
  timing_source: 'message_events';
}

/**
 * Why a failed turn ended, as a fixed reason. The stored message never
 * reaches admin pages: it can quote the owner's prompt, code or the agent's
 * output.
 */
export type AdminRunFailureReason =
  | 'agent_error'
  | 'agent_exited'
  | 'setup_failed'
  | 'timed_out'
  | 'repository_too_large'
  | 'site_misconfigured'
  | 'sign_in_required'
  | 'sandbox_failed'
  | 'agent_missing'
  | 'dispatch_failed'
  | 'host_error'
  | 'sandbox_not_restored'
  | 'finalization_expired'
  | 'server_lost'
  | 'unrecognized'
  | 'not_recorded';

export interface AdminRunFailure {
  reason: AdminRunFailureReason;
  /** The exit code the message names, for an agent or setup exit. */
  exit_code?: number | null;
}

export interface AdminRunDetail {
  run: AdminRun;
  attempts: AdminAttempt[];
  usage: AgentJobUsageApi;
  /** Null when the run recorded no activity to estimate from. */
  session_statistics: AdminSessionStatistics | null;
  /** The sandbox the turn's session is a member of now, if any. */
  sandbox_id?: string | null;
  /** Null unless the turn failed. */
  failure?: AdminRunFailure | null;
}

function query(values: Record<string, string | number | undefined>): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined && value !== '') params.set(key, String(value));
  }
  return params.size ? `?${params}` : '';
}

function runPath(jobId: string): string {
  return `${RUNS}/${encodeURIComponent(jobId)}`;
}

export function getAdminRuns(
  filters: AdminRunFilters,
  signal?: AbortSignal,
): Promise<AdminRunsPage> {
  return getJson(`${RUNS}${query({ ...filters })}`, signal);
}

export function getAdminRun(jobId: string, signal?: AbortSignal): Promise<AdminRunDetail> {
  return getJson(runPath(jobId), signal);
}

export function getAdminAttemptResources(
  jobId: string,
  attemptId: number,
  signal?: AbortSignal,
): Promise<AgentAttemptTelemetryApi> {
  return getJson(`${runPath(jobId)}/attempts/${attemptId}/resources`, signal);
}
