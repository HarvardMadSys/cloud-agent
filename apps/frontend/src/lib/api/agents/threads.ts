import { fetchWithAuth, jsonOrThrow } from '../client';
import { getJsonOrNull, requestJson, withQuery } from '../request';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import type { AgentJobApi } from './jobs';

export interface AgentThreadMessageApi {
  id: number;
  role: 'user' | 'assistant';
  content: string;
  content_truncated?: boolean;
  content_length?: number | null;
  next_offset?: number | null;
  turn_no?: number | null;
  job_id: string;
  created_at: string | null;
  /** Sent into this job's turn while it ran; it reads among the turn's replies. */
  mid_turn?: boolean;
}

export interface AgentThreadApi {
  archived_at?: string | null;
  thread_id: string;
  title?: string;
  repo?: string | null;
  messages: AgentThreadMessageApi[];
  jobs: AgentJobApi[];
  current_job_id?: string | null;
  next_cursor?: string | null;
  sync_cursor?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  /**
   * The conversation this one was copied from, while its owner still has it; `job_id` is the turn
   * it was copied at.
   */
  forked_from?: AgentThreadForkSourceApi | null;
}

export interface AgentThreadForkSourceApi {
  job_id: string;
  thread_id: string;
  title: string;
}

/** A null field is one the runtime does not report: shown as a dash, never as zero. */
export interface AgentThreadStatsApi {
  thread_id: string;
  turns: number;
  tool_calls: number;
  failed_tool_calls: number;
  wall_seconds: number;
  model_seconds: number;
  tool_seconds: number;
  /** Turn start to first completed output, startup included; not time to first token. */
  first_output_seconds: number | null;
  /** The runtime's raw counter: Codex's includes the cache, Claude Code's and pi's do not. */
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  /** Codex reports a missing count as 0. */
  cache_write_tokens: number | null;
  /** Null when input cannot be split. */
  uncached_input_tokens: number | null;
  /** Cache reads over all input. */
  cache_hit_ratio: number | null;
  output_tokens_per_second: number | null;
  tokens_source: string;
  timing_source: string;
}

export interface AgentConversationApi {
  job: AgentJobApi;
  title: string;
  archived: boolean;
  last_activity_at: string | null;
  /** The conversation this one was copied from, while its owner still has it. */
  forked_from_thread_id?: string | null;
}

/** A longer `q` is refused (422). */
export const CONVERSATION_SEARCH_MAX_CHARS = 200;

export const repoQuery = (repo?: string) =>
  isTemporaryWorkspace(repo) ? { temporary: true } : { repo };

export async function listAgentConversations(
  options: {
    q?: string;
    /** A repository, or `TEMPORARY_WORKSPACE`. */
    repo?: string;
    includeArchived?: boolean;
    pinned?: boolean;
    cursor?: string;
    limit?: number;
  } = {},
  signal?: AbortSignal,
): Promise<{ conversations: AgentConversationApi[]; next_cursor: string | null }> {
  const path = withQuery('/v1/agent/conversations', {
    limit: options.limit ?? 50,
    q: options.q,
    ...repoQuery(options.repo),
    include_archived: options.includeArchived || undefined,
    pinned: options.pinned,
    cursor: options.cursor,
  });
  return requestJson(path, { signal });
}

export interface AgentProjectApi {
  /** Null groups the temporary workspaces. */
  repo: string | null;
  /** Conversations, not turns. */
  task_count: number;
  /** Non-terminal jobs, so that a collapsed project can still show live work. */
  active_count: number;
  last_activity_at: string | null;
  pinned_count?: number;
  pinned_at?: string | null;
  /**
   * Opaque; changes when the project's list must be read again. Absent on a folder the sidebar adds
   * itself.
   */
  refresh_token?: string | null;
  /** Opaque; a change needs a full read, not an activity merge. */
  membership_token?: string | null;
}

/** Separate from the job list, whose newest-first window leaves out dormant projects. */
export async function listAgentProjects(archived = false): Promise<AgentProjectApi[]> {
  const path = `/v1/agent/projects${archived ? '?archived=true' : ''}`;
  return (await requestJson<{ projects: AgentProjectApi[] }>(path)).projects;
}

export interface ThreadHistoryOptions {
  cursor?: string;
  after?: string;
  anchor?: boolean;
  limit?: number;
}

export async function getAgentJobThread(
  jobId: string,
  options: ThreadHistoryOptions = {},
): Promise<AgentThreadApi | null> {
  const path = withQuery(`/v1/agent/jobs/${encodeURIComponent(jobId)}/thread`, { ...options });
  const resp = await fetchWithAuth(path);
  if (resp.status === 404) return null;
  return jsonOrThrow<AgentThreadApi>(resp);
}

export async function getAgentThreadStats(
  jobId: string,
  signal?: AbortSignal,
): Promise<AgentThreadStatsApi | null> {
  return getJsonOrNull(`/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/stats`, signal);
}

export async function getAgentThreadMessage(
  jobId: string,
  messageId: number,
  offset: number,
): Promise<AgentThreadMessageApi> {
  return requestJson(
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/messages/${messageId}?offset=${offset}`,
  );
}
