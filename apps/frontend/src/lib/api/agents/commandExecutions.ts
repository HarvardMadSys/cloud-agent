import type { ApiSchemas } from '../generated';
import { getJsonOrNull, withQuery } from '../request';
import type { Sent } from '../sent';

// A missing exit code is unknown, not zero, and a capped read still reports the conversation's true
// total.

export type CommandStatus = ApiSchemas['CommandExecution']['status'];
export type CommandFilter = keyof ApiSchemas['CommandCounts'];
export type CommandSort = 'latest' | 'slowest';
export type CommandDurationBasis = NonNullable<ApiSchemas['CommandExecution']['duration_basis']>;

export type CommandExecutionApi = Sent<ApiSchemas['CommandExecution']>;

export type CommandProgramApi = Sent<ApiSchemas['CommandProgram']>;

export type CommandSummaryApi = Sent<ApiSchemas['CommandSummary']>;

export type CommandCoverageApi = Sent<ApiSchemas['CommandCoverage']>;

/** The schema leaves `repeats` an open object; the server sends the command and its count. */
export type CommandAttentionApi = Sent<Omit<ApiSchemas['CommandAttention'], 'repeats'>> & {
  repeats: { command: string; count: number } | null;
};

export type CommandPageApi = Sent<ApiSchemas['CommandPage']>;

export type ThreadCommandsApi = Sent<Omit<ApiSchemas['CommandExecutions'], 'attention'>> & {
  attention: CommandAttentionApi;
};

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
