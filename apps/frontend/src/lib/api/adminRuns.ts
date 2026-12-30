import type {
  AgentAttemptTrajectoryApi,
  AgentJobApiState,
  AgentJobUsageApi,
  RunResourceSummaryApi,
} from './agents';
import type { ApiSchemas } from './generated';
import { getJson, withQuery } from './request';
import type { Sent } from './sent';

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

/** A run's state is one the client knows; its resources are read as a turn's are. */
export type AdminRun = Omit<Sent<ApiSchemas['AdminRun']>, 'resource_summary' | 'state'> & {
  resource_summary: RunResourceSummaryApi | null;
  state: AgentJobApiState;
};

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

export type AdminRunsPage = Omit<Sent<ApiSchemas['AdminRunList']>, 'runs'> & { runs: AdminRun[] };

/** What the counts are held to: they tell every result. */
export type AdminRunCountFilters = Omit<AdminRunFilters, 'state' | 'cursor' | 'limit'> & {
  step_hours: number;
};

/** The turns of a window by when they were created; a step without any is left out. */
export type AdminRunCounts = Sent<ApiSchemas['AdminRunCounts']>;

export type AdminAttempt = Sent<ApiSchemas['AdminAttempt']>;

/** Turn start to first recorded output, startup included; not TTFT. */
export type AdminSessionStatistics = Sent<ApiSchemas['SessionStatistics']>;

/**
 * A fixed reason: the stored message can quote the owner's prompt, code or output, so it never
 * reaches admin pages.
 */
export type AdminRunFailureReason = AdminRunFailure['reason'];

export type AdminRunFailure = Sent<ApiSchemas['AdminRunFailure']>;

/** Why a turn has not begun, and what that is about. */
export type AdminTurnWait = Sent<ApiSchemas['AdminTurnWait']>;

/** The usage is read as a turn's is. */
export type AdminRunDetail = Omit<Sent<ApiSchemas['AdminRunDetail']>, 'run' | 'usage' | 'wait'> & {
  run: AdminRun;
  usage: AgentJobUsageApi;
  /** `null` for a turn that does not wait; missing while a back end without it serves the page. */
  wait?: AdminTurnWait | null;
};

/** `member_window`: what the sandbox measured of all the attempt's processes together. */
export type AdminAttemptTrajectory = AgentAttemptTrajectoryApi &
  Pick<Sent<ApiSchemas['AdminAttemptTrajectory']>, 'member_window'>;

function runPath(jobId: string): string {
  return `${RUNS}/${encodeURIComponent(jobId)}`;
}

export function getAdminRuns(
  filters: AdminRunFilters,
  signal?: AbortSignal,
): Promise<AdminRunsPage> {
  return getJson(withQuery(RUNS, { ...filters }), signal);
}

export function getAdminRunCounts(
  filters: AdminRunCountFilters,
  signal?: AbortSignal,
): Promise<AdminRunCounts> {
  return getJson(withQuery(`${RUNS}/counts`, { ...filters }), signal);
}

export function getAdminRun(jobId: string, signal?: AbortSignal): Promise<AdminRunDetail> {
  return getJson(runPath(jobId), signal);
}

const trajectoryPath = (jobId: string, attemptId: number) =>
  `${runPath(jobId)}/attempts/${attemptId}/trajectory`;

/** The spans of the attempt itself, its tool calls and its processes. */
export function getAdminAttemptTrajectory(
  jobId: string,
  attemptId: number,
  signal?: AbortSignal,
): Promise<AdminAttemptTrajectory> {
  return getJson(trajectoryPath(jobId, attemptId), signal);
}

/** The spans of the attempt itself and of the stages it started in. */
export function getAdminAttemptStages(
  jobId: string,
  attemptId: number,
  signal?: AbortSignal,
): Promise<AdminAttemptTrajectory> {
  return getJson(withQuery(trajectoryPath(jobId, attemptId), { kind: 'stage' }), signal);
}
