import type { AdminRun, AdminRunFilters, AdminTurnWait } from './adminRuns';
import type { ApiSchemas } from './generated';
import { getJson, withQuery } from './request';
import type { Sent } from './sent';

export type AdminConversationMatch = Sent<ApiSchemas['AdminConversationMatch']>;

export type AdminConversationsPage = Sent<ApiSchemas['AdminConversationList']>;

/** A turn is read as the runs list reads a run. */
type AdminConversationTurn = AdminRun &
  Pick<Sent<ApiSchemas['AdminConversationTurn']>, 'fork_source_job_id' | 'matches_filters'>;

export type AdminConversationDetail = Omit<
  Sent<ApiSchemas['AdminConversationDetail']>,
  'turns' | 'wait'
> & {
  turns: AdminConversationTurn[];
  /** `null` when the newest turn does not wait; missing from a back end without it. */
  wait?: AdminTurnWait | null;
};

export function conversationQuery(filters: AdminRunFilters): string {
  return withQuery('', { ...filters });
}

export function conversationHref(threadId: string, filters: AdminRunFilters = {}): string {
  const context = { ...filters };
  delete context.cursor;
  delete context.limit;
  return `/admin/sessions/${encodeURIComponent(threadId)}${conversationQuery(context)}`;
}

export function getAdminConversations(
  filters: AdminRunFilters,
  signal?: AbortSignal,
): Promise<AdminConversationsPage> {
  return getJson(`/admin/agent/conversations${conversationQuery(filters)}`, signal);
}

export function getAdminConversation(
  threadId: string,
  filters: AdminRunFilters = {},
  signal?: AbortSignal,
): Promise<AdminConversationDetail> {
  return getJson(
    `/admin/agent/conversations/${encodeURIComponent(threadId)}${conversationQuery(filters)}`,
    signal,
  );
}
