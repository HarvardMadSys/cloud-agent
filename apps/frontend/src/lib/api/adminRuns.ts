import type {
  AgentAttemptTelemetryApi,
  AgentJobApiState,
  AgentJobUsageApi,
  RunResourceSummaryApi,
} from './agents';
import { getJson, withQuery } from './request';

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

export interface AdminRun {
  id: string;
  title: string | null;
  thread_id: string | null;
  turn_no: number;
  user_id: string;
  repo: string | null;
  runtime: string;
  model: string;
  reasoning_effort: string | null;
  execution_profile: string;
  state: AgentJobApiState;
  created_at: string;
  updated_at: string;
  hosts: string[];
  /** Labels, or runner IDs where a host reported none. */
  physical_hosts: string[];
  tool_calls: number;
  /** Null when not collected, never zero. */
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
  physical_host?: string | null;
  status: string;
  started_at: string;
  finished_at: string | null;
}

export interface AdminSessionStatistics {
  model_seconds: number | null;
  tool_seconds: number | null;
  /** Turn start to first recorded output, startup included; not TTFT. */
  first_output_seconds: number | null;
  output_tokens_per_second: number | null;
  timing_source: 'message_events';
}

/**
 * A fixed reason: the stored message can quote the owner's prompt, code or output, so it never
 * reaches admin pages.
 */
export type AdminRunFailureReason =
  | 'agent_error'
  | 'agent_server_failed'
  | 'agent_exited'
  | 'setup_failed'
  | 'timed_out'
  | 'repository_too_large'
  | 'site_misconfigured'
  | 'sign_in_required'
  | 'sandbox_failed'
  | 'sandbox_not_prepared'
  | 'agent_not_started'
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
  exit_code?: number | null;
}

export interface AdminRunDetail {
  run: AdminRun;
  attempts: AdminAttempt[];
  usage: AgentJobUsageApi;
  session_statistics: AdminSessionStatistics | null;
  sandbox_id?: string | null;
  failure?: AdminRunFailure | null;
}

function runPath(jobId: string): string {
  return `${RUNS}/${encodeURIComponent(jobId)}`;
}

export function getAdminRuns(
  filters: AdminRunFilters,
  signal?: AbortSignal,
): Promise<AdminRunsPage> {
  return getJson(withQuery(RUNS, { ...filters }), signal);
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
