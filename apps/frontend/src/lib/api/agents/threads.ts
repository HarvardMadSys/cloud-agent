import { fetchWithAuth, jsonOrThrow } from '../client';
import { config } from '@/config/env';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import type { AgentJobApi } from './jobs';

const API_BASE = config.apiBase;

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
  /**
   * A message the owner sent into this job's turn while it ran, not the prompt
   * that started it. It reads among the turn's replies, where it was sent.
   */
  mid_turn?: boolean;
}

export interface AgentThreadApi {
  archived_at?: string | null;
  thread_id: string;
  title?: string;
  /** Null for a temporary workspace. */
  repo?: string | null;
  messages: AgentThreadMessageApi[];
  jobs: AgentJobApi[];
  current_job_id?: string | null;
  next_cursor?: string | null;
  sync_cursor?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  /**
   * The conversation a Fork, an Edit & rewind or a side chat copied this one
   * from, while its owner still has it. `job_id` is the source's turn the copy
   * was made at; its address opens that conversation.
   */
  forked_from?: AgentThreadForkSourceApi | null;
}

export interface AgentThreadForkSourceApi {
  job_id: string;
  thread_id: string;
  /** The source's title as it is now. */
  title: string;
}

/**
 * Aggregate numbers for a thread. A null field means the thread's runtime
 * does not report that measure — render it as a dash, never as a zero.
 */
export interface AgentThreadStatsApi {
  thread_id: string;
  turns: number;
  tool_calls: number;
  failed_tool_calls: number;
  wall_seconds: number;
  model_seconds: number;
  tool_seconds: number;
  /**
   * Turn start to first completed output event, startup included. Not time to
   * first token.
   */
  first_output_seconds: number | null;
  /** The runtime's raw input counter; Codex's includes the cache, Claude Code's and pi's do not. */
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  /** Codex reports a missing count as 0. */
  cache_write_tokens: number | null;
  /** Input not reported as a cache read or write; null when it cannot be split. */
  uncached_input_tokens: number | null;
  /** Cache reads over all input; null when uncached_input_tokens is. */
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
}

/** The longest `q` the conversation list accepts; a longer one is refused (422). */
export const CONVERSATION_SEARCH_MAX_CHARS = 200;

export async function listAgentConversations(
  options: {
    q?: string;
    /** One project's key: a repository, or `TEMPORARY_WORKSPACE` for those without one. */
    repo?: string;
    includeArchived?: boolean;
    pinned?: boolean;
    cursor?: string;
    limit?: number;
  } = {},
  signal?: AbortSignal,
): Promise<{ conversations: AgentConversationApi[]; next_cursor: string | null }> {
  const query = new URLSearchParams({ limit: String(options.limit ?? 50) });
  if (options.q) query.set('q', options.q);
  if (options.repo) {
    if (isTemporaryWorkspace(options.repo)) query.set('temporary', 'true');
    else query.set('repo', options.repo);
  }
  if (options.includeArchived) query.set('include_archived', 'true');
  if (options.pinned !== undefined) query.set('pinned', String(options.pinned));
  if (options.cursor) query.set('cursor', options.cursor);
  return jsonOrThrow(await fetchWithAuth(API_BASE, `/v1/agent/conversations?${query}`, { signal }));
}

export interface AgentProjectApi {
  /** Null groups the temporary workspaces, which have no repository. */
  repo: string | null;
  /** Conversations, not turns. */
  task_count: number;
  /** Non-terminal jobs, so a collapsed project can still show live work. */
  active_count: number;
  last_activity_at: string | null;
  pinned_count?: number;
  pinned_at?: string | null;
  /**
   * Opaque grouped-list invalidation token. The server sends one for every
   * project; a folder the sidebar adds for an empty workspace has none.
   */
  refresh_token?: string | null;
  /** Changes to folder membership require a full read, not an activity merge. */
  membership_token?: string | null;
}

/**
 * Every repo the caller has tasks in, most recently active first.
 *
 * Separate from the job list because the sidebar's folder tree must include
 * projects with no activity inside the newest-first job window — listing only
 * the repos present in that page would make dormant projects disappear.
 */
export async function listAgentProjects(archived = false): Promise<AgentProjectApi[]> {
  const query = archived ? '?archived=true' : '';
  const resp = await fetchWithAuth(API_BASE, `/v1/agent/projects${query}`);
  const body = await jsonOrThrow<{ projects: AgentProjectApi[] }>(resp);
  return body.projects;
}

/** Load the conversation containing a job. Old standalone jobs return null. */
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
  const params = new URLSearchParams();
  if (options.cursor) params.set('cursor', options.cursor);
  if (options.after) params.set('after', options.after);
  if (options.anchor) params.set('anchor', 'true');
  if (options.limit) params.set('limit', String(options.limit));
  const query = params.size ? `?${params}` : '';
  const resp = await fetchWithAuth(
    API_BASE,
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread${query}`,
  );
  if (resp.status === 404) return null;
  return jsonOrThrow<AgentThreadApi>(resp);
}

/** Load a thread's aggregate stats. Old standalone jobs return null. */
export async function getAgentThreadStats(
  jobId: string,
  signal?: AbortSignal,
): Promise<AgentThreadStatsApi | null> {
  const resp = await fetchWithAuth(
    API_BASE,
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/stats`,
    { signal },
  );
  if (resp.status === 404) return null;
  return jsonOrThrow<AgentThreadStatsApi>(resp);
}

/** Read the next bounded Unicode-character chunk of an explicitly expanded message. */
export async function getAgentThreadMessage(
  jobId: string,
  messageId: number,
  offset: number,
): Promise<AgentThreadMessageApi> {
  const path = `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/messages/${messageId}?offset=${offset}`;
  return jsonOrThrow(await fetchWithAuth(API_BASE, path));
}
