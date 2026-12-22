import { getJsonOrNull, withQuery } from '../request';

// A missing exit code is unknown, not zero, and a capped read still reports the conversation's true
// total.

export type CommandStatus = 'running' | 'completed' | 'failed' | 'unknown';
export type CommandFilter = 'all' | 'failed' | 'slow' | 'background';
export type CommandSort = 'latest' | 'slowest';
export type CommandDurationBasis = 'recorded' | 'events';

export interface CommandExecutionApi {
  id: string;
  job_id: string;
  turn_no: number;
  attempt_no: number;
  command: string;
  command_truncated: boolean;
  cwd: string | null;
  status: CommandStatus;
  exit_code: number | null;
  tool_error: boolean;
  background: boolean;
  superseded: boolean;
  duration_ms: number | null;
  duration_basis: CommandDurationBasis | null;
  at: string | null;
  event_id: number | null;
  result_event_id: number | null;
  output_preview: string;
  output_chars: number;
  output_truncated: boolean;
  program: string;
}

export interface CommandProgramApi {
  name: string;
  count: number;
  share: number;
}

export interface CommandSummaryApi {
  total: number;
  settled: number;
  failed: number;
  failure_rate: number | null;
  cumulative_ms: number;
  durations_known: number;
  durations_missing: number;
  background: number;
}

export interface CommandCoverageApi {
  executions_total: number;
  executions_covered: number;
  truncated: boolean;
  copied_jobs_excluded: number;
  unsupported_runtimes: string[];
  /** A batch of results hit its bound: a late outcome may be missing. */
  results_partial: boolean;
}

export interface CommandAttentionApi {
  slowest: CommandExecutionApi | null;
  failing: CommandProgramApi | null;
  repeats: { command: string; count: number } | null;
  background: number;
}

export interface CommandPageApi {
  total: number;
  next_cursor: string | null;
}

export interface ThreadCommandsApi {
  slow_cutoff_ms: number;
  summary: CommandSummaryApi;
  coverage: CommandCoverageApi;
  counts: Record<CommandFilter, number>;
  attention: CommandAttentionApi;
  programs: CommandProgramApi[];
  executions: CommandExecutionApi[];
  page: CommandPageApi;
  program: string | null;
}

export interface CommandQuery {
  filter?: CommandFilter;
  sort?: CommandSort;
  q?: string;
  program?: string | null;
  cursor?: string | null;
  limit?: number;
}

/** Null when the conversation is not the caller's. */
export async function getThreadContextCommands(
  jobId: string,
  query: CommandQuery = {},
  signal?: AbortSignal,
): Promise<ThreadCommandsApi | null> {
  const path = `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/context/commands`;
  const params = {
    filter: query.filter === 'all' ? undefined : query.filter,
    sort: query.sort === 'latest' ? undefined : query.sort,
    q: query.q,
    program: query.program,
    cursor: query.cursor,
    limit: query.limit,
  };
  return getJsonOrNull(withQuery(path, params), signal);
}
