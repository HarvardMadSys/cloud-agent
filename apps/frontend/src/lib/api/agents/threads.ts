import { fetchWithAuth, jsonOrThrow } from '../client';
import type { ApiSchemas } from '../generated';
import { getJsonOrNull, requestJson, withQuery } from '../request';
import { isNamedProject, isTemporaryWorkspace, namedProjectId } from '@/lib/temporaryWorkspace';
import type { AgentJobApi } from './jobs';

/** A thread's messages are only ever the user's or the assistant's. */
export type AgentThreadMessageApi = Omit<ApiSchemas['AgentThreadMessageResponse'], 'role'> & {
  role: 'user' | 'assistant';
};

export type AgentThreadApi = Omit<ApiSchemas['AgentThreadResponse'], 'jobs' | 'messages'> & {
  jobs: AgentJobApi[];
  messages: AgentThreadMessageApi[];
};

export type AgentThreadForkSourceApi = ApiSchemas['AgentThreadForkSource'];

/** Every field is sent; one the runtime does not report is null, shown as a dash, never as zero. */
export type AgentThreadStatsApi = Required<ApiSchemas['AgentThreadStatsResponse']>;

export type AgentConversationApi = Omit<ApiSchemas['AgentConversation'], 'job'> & {
  job: AgentJobApi;
};

export type SideChatApi = ApiSchemas['AgentSideChat'];

/** The side chats of a conversation, the one last active first. */
export async function listSideChats(threadId: string): Promise<SideChatApi[]> {
  const answer = await requestJson<ApiSchemas['AgentSideChatsResponse']>(
    `/v1/agent/threads/${encodeURIComponent(threadId)}/side-chats`,
  );
  return answer.side_chats;
}

/** A longer `q` is refused (422). */
export const CONVERSATION_SEARCH_MAX_CHARS = 200;

export const repoQuery = (repo?: string) =>
  isTemporaryWorkspace(repo)
    ? { temporary: true }
    : isNamedProject(repo)
      ? { project_id: namedProjectId(repo) ?? undefined }
      : { repo };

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

export type AgentProjectApi = ApiSchemas['AgentProject'];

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
