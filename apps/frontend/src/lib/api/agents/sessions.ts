import { jsonRequest, requestJson, withQuery } from '../request';
import { announceAgentSessionsChanged } from '../agentSessionEvents';
import type { AgentJobApi } from './jobs';
import { repoQuery } from './threads';

export interface AgentThreadArchiveApi {
  thread_id: string;
}

export type AgentSessionState =
  | 'running'
  | 'queued'
  | 'idle'
  | 'needs_review'
  | 'done'
  | 'failed'
  | 'cancelled';

export interface AgentSessionApi {
  thread_id: string;
  title: string;
  archived_at: string | null;
  job: AgentJobApi;
  can_delete: boolean;
}

export interface AgentSessionProjectApi {
  /** Null counts the temporary workspaces. */
  repo: string | null;
  count: number;
}

export interface AgentSessionListApi {
  sessions: AgentSessionApi[];
  total: number | null;
  next_cursor: string | null;
  /** Honor search and state, but not the repository filter; null when omitted. */
  projects: AgentSessionProjectApi[] | null;
}

export interface AgentSessionListOptions {
  archived?: boolean;
  includeSummary?: boolean;
  limit?: number;
  cursor?: string;
  search?: string;
  /** A repository, or `TEMPORARY_WORKSPACE`. */
  repo?: string;
  state?: AgentSessionState;
}

export async function listAgentSessions(
  options: AgentSessionListOptions = {},
  signal?: AbortSignal,
): Promise<AgentSessionListApi> {
  const path = withQuery('/v1/agent/sessions', {
    archived: options.archived ?? true,
    limit: options.limit ?? 50,
    cursor: options.cursor,
    search: options.search,
    ...repoQuery(options.repo),
    state: options.state,
    include_summary: options.includeSummary,
  });
  return requestJson(path, { signal });
}

/** The backend's bound on an explicit selection. */
export const AGENT_SESSION_SELECTION_LIMIT = 1000;

/** A longer `search` is refused (422). */
export const AGENT_SESSION_SEARCH_MAX_CHARS = 200;

export async function setAgentSessionsArchived(
  threadIds: string[],
  archived: boolean,
): Promise<{ sessions: AgentThreadArchiveApi[] }> {
  const result = await requestJson<{ sessions: AgentThreadArchiveApi[] }>(
    '/v1/agent/sessions/archive',
    jsonRequest('POST', { thread_ids: threadIds, archived }),
  );
  announceAgentSessionsChanged({ threadIds: result.sessions.map((s) => s.thread_id), archived });
  return result;
}

export async function deleteAgentSessions(threadIds: string[]): Promise<{ thread_ids: string[] }> {
  const result = await requestJson<{ thread_ids: string[] }>(
    '/v1/agent/sessions/delete',
    jsonRequest('POST', { thread_ids: threadIds }),
  );
  announceAgentSessionsChanged({ threadIds: result.thread_ids, deleted: true });
  return result;
}

const jobPath = (jobId: string, suffix: string) =>
  `/v1/agent/jobs/${encodeURIComponent(jobId)}${suffix}`;

export async function archiveAgentJob(jobId: string): Promise<AgentThreadArchiveApi> {
  const result = await requestJson<AgentThreadArchiveApi>(jobPath(jobId, '/archive'), {
    method: 'POST',
  });
  announceAgentSessionsChanged({ threadIds: [result.thread_id], archived: true });
  return result;
}

export async function restoreAgentJob(jobId: string): Promise<AgentThreadArchiveApi> {
  const result = await requestJson<AgentThreadArchiveApi>(jobPath(jobId, '/archive'), {
    method: 'DELETE',
  });
  announceAgentSessionsChanged({ threadIds: [result.thread_id], archived: false });
  return result;
}

export async function renameAgentJob(jobId: string, title: string): Promise<{ title: string }> {
  const result = await requestJson<{ thread_id: string; title: string }>(
    jobPath(jobId, '/title'),
    jsonRequest('PATCH', { title }),
  );
  announceAgentSessionsChanged({ threadIds: [result.thread_id], title: result.title });
  return result;
}

export interface AgentThreadPinApi {
  thread_id: string;
  pinned: boolean;
  pinned_at: string | null;
}

export async function pinAgentJob(jobId: string): Promise<AgentThreadPinApi> {
  const result = await requestJson<AgentThreadPinApi>(jobPath(jobId, '/pin'), { method: 'POST' });
  announceAgentSessionsChanged({ threadIds: [result.thread_id], pinnedAt: result.pinned_at });
  return result;
}

export async function unpinAgentJob(jobId: string): Promise<AgentThreadPinApi> {
  const result = await requestJson<AgentThreadPinApi>(jobPath(jobId, '/pin'), { method: 'DELETE' });
  announceAgentSessionsChanged({ threadIds: [result.thread_id], pinnedAt: result.pinned_at });
  return result;
}
