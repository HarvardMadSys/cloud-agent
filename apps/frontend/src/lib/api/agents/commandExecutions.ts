import type { ApiSchemas } from '../generated';
import { getJsonOrNull, withQuery } from '../request';
import type { Sent } from '../sent';

// A missing exit code is unknown, not zero, and a capped read still reports the conversation's true
// total.

export type CommandStatus = ApiSchemas['CommandExecution']['status'];
export type CommandFilter = keyof ApiSchemas['CommandCounts'];
export type CommandSort = 'latest' | 'slowest';

export type CommandExecutionApi = Sent<ApiSchemas['CommandExecution']>;

export type CommandProgramApi = Sent<ApiSchemas['CommandProgram']>;

export type CommandSummaryApi = Sent<ApiSchemas['CommandSummary']>;

export type CommandCoverageApi = Sent<ApiSchemas['CommandCoverage']>;

export type CommandAttentionApi = Sent<ApiSchemas['CommandAttention']>;

export type CommandPageApi = Sent<ApiSchemas['CommandPage']>;

export type ThreadCommandsApi = Sent<ApiSchemas['CommandExecutions']>;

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
