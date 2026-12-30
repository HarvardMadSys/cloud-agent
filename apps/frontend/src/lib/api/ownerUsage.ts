import type { ApiSchemas } from './generated';
import { getJson, withQuery } from './request';
import type { Sent } from './sent';

const USAGE = '/v1/agent/usage';

export type ContainerState = ApiSchemas['OwnerContainer']['state'];

export type OwnerContainer = Sent<ApiSchemas['OwnerContainer']>;

/** `current` sums over running containers with a fresh sample; the rest are counted. */
export type OwnerContainerList = Sent<ApiSchemas['OwnerContainerList']>;

/** `measured_seconds` is the running time covered by samples; CPU and memory describe only it. */
export type OwnerResourceTotals = Sent<ApiSchemas['OwnerResourceTotals']>;
export type OwnerResourceDay = Sent<ApiSchemas['OwnerResourceDay']>;

/** UTC days. */
export type UsageRangePreset = ApiSchemas['UsageRange']['preset'];
export const USAGE_RANGE_PRESETS: readonly UsageRangePreset[] = ['today', '7d', '30d', 'all'];
export type UsageBucket = ApiSchemas['UsageRange']['bucket'];

/** `first_record_at` is the earliest retained record, for `all`. */
export type UsageRange = Sent<ApiSchemas['UsageRange']>;

export type OwnerResourceHistory = Sent<ApiSchemas['OwnerResourceHistory']>;

/** `days` come in the order a chart stacks them. */
export type OwnerTokenUsage = Sent<ApiSchemas['OwnerTokenUsage']>;

export type ContextSort = 'recent' | 'peak' | 'compactions' | 'requests';
export const CONTEXT_SORTS: readonly ContextSort[] = ['recent', 'peak', 'compactions', 'requests'];

/**
 * Recorded content is an estimate that counts each stored item once; the reported sizes are the
 * CLI's, summed over requests, so retained text counts once per request.
 */
export type RecordedCategory = ApiSchemas['RecordedComposition']['categories'][number]['key'];

export type ContextComposition = Sent<ApiSchemas['ContextComposition']>;

/** `prompt_tokens` is as the provider reported it, summed over the day's requests. */
export type ContextActivityDay = Sent<ApiSchemas['ContextActivityDay']>;

/** A repository, or a named project (`project_id`), or with neither the temporary workspaces. */
export type ContextProject = Sent<ApiSchemas['ContextProject']>;

/** Applied by the server, over the whole range. */
export interface ContextInsightsFilters {
  q: string;
  repo: string | null;
  temporary: boolean;
  /** A named project; the name is for the control that shows it. */
  project: { id: string; name: string } | null;
  day: string | null;
}

/** `usage` is null when none was recorded. */
export type ConversationContext = Sent<ApiSchemas['ConversationContext']>;

/**
 * `activity` and `projects` come on the first page only and ignore the day and project filters;
 * `composition` too, summed over every matching conversation.
 */
export type ContextInsightsPage = Sent<ApiSchemas['ContextInsightsPage']>;

export async function getOwnerContainers(
  options: { cursor?: string | null; limit?: number } = {},
): Promise<OwnerContainerList> {
  return getJson(withQuery(`${USAGE}/containers`, options));
}

export async function getOwnerResources(
  range: UsageRangePreset,
  signal?: AbortSignal,
): Promise<OwnerResourceHistory> {
  return getJson(`${USAGE}/resources?range=${range}`, signal);
}

export async function getOwnerTokens(
  range: UsageRangePreset,
  signal?: AbortSignal,
): Promise<OwnerTokenUsage> {
  return getJson(`${USAGE}/tokens?range=${range}`, signal);
}

export async function getContextInsights(options: {
  range: UsageRangePreset;
  sort: ContextSort;
  cursor?: string | null;
  limit?: number;
  filters?: Partial<ContextInsightsFilters>;
  signal?: AbortSignal;
}): Promise<ContextInsightsPage> {
  const { q, repo, temporary, project, day } = options.filters ?? {};
  const path = withQuery(`${USAGE}/context`, {
    range: options.range,
    sort: options.sort,
    q: q?.trim(),
    repo,
    temporary: (!repo && temporary) || undefined,
    project_id: project?.id,
    day,
    cursor: options.cursor,
    limit: options.limit,
  });
  return getJson(path, options.signal);
}
