import type { AdminUsageAggregate, AdminUsageBreakdown, AdminUsageDay } from './adminUsage';
import { getJson, withQuery } from './request';

const USAGE = '/v1/agent/usage';

export type ContainerState =
  | 'starting'
  | 'running'
  | 'stopping'
  | 'stopped'
  | 'stored'
  | 'deleting'
  | 'unavailable';

interface OwnerContainerChat {
  /** The chat's latest turn, which a chat link opens. */
  job_id: string | null;
  title: string | null;
  archived: boolean;
}

interface OwnerContainerReading {
  cpu_cores: number | null;
  memory_bytes: number | null;
  stale: boolean;
}

export interface OwnerContainer {
  id: string;
  state: ContainerState;
  repo: string | null;
  chats: OwnerContainerChat[];
  chat_count: number;
  cpu_limit_cores: number | null;
  memory_limit_bytes: number | null;
  reading: OwnerContainerReading | null;
  last_activity_at: string;
  /** When an idle running container stops by itself. */
  idle_deadline: string | null;
}

export interface OwnerContainerList {
  counts: Partial<Record<ContainerState, number>>;
  total_count: number;
  /** Sums over running containers with a fresh sample; the rest are counted. */
  current: { cpu_cores: number; memory_bytes: number; unmeasured: number };
  containers: OwnerContainer[];
  next_cursor: string | null;
}

export interface OwnerResourceTotals {
  running_seconds: number;
  /** Running time covered by samples; CPU and memory describe only this. */
  measured_seconds: number;
  cpu_core_seconds: number;
  memory_byte_seconds: number;
}

export interface OwnerResourceDay extends OwnerResourceTotals {
  date: string;
  until: string;
}

/** UTC days. */
export type UsageRangePreset = 'today' | '7d' | '30d' | 'all';
export const USAGE_RANGE_PRESETS: readonly UsageRangePreset[] = ['today', '7d', '30d', 'all'];
export type UsageBucket = 'day' | 'week' | 'month';

export interface UsageRange {
  preset: UsageRangePreset;
  since: string;
  until: string;
  bucket: UsageBucket;
  /** The earliest retained record, for `all`. */
  first_record_at: string | null;
}

export interface OwnerResourceHistory {
  generated_at: string;
  totals: OwnerResourceTotals;
  days: OwnerResourceDay[];
  period: UsageRange | null;
}

export interface OwnerTokenUsage {
  generated_at: string;
  summary: AdminUsageAggregate;
  /** In the order a chart stacks them. */
  days: AdminUsageDay[];
  by_model: AdminUsageBreakdown;
  period: UsageRange | null;
}

export type ContextSort = 'recent' | 'peak' | 'compactions' | 'requests';
export const CONTEXT_SORTS: readonly ContextSort[] = ['recent', 'peak', 'compactions', 'requests'];

/**
 * Recorded content is an estimate that counts each stored item once; the reported sizes are the
 * CLI's, summed over requests, so retained text counts once per request.
 */
export type RecordedCategory =
  | 'turn_prompts'
  | 'platform_context'
  | 'user_messages'
  | 'assistant'
  | 'reasoning'
  | 'tool_calls'
  | 'tool_results'
  | 'compaction_summary'
  | 'injected';

export interface ContextComposition {
  recorded: {
    categories: { key: RecordedCategory; tokens: number }[];
    total_tokens: number;
    turns: number;
    turns_profiled: number;
    turns_truncated: number;
  };
}

export interface ContextActivityDay {
  day: string;
  turns: number;
  conversations: number;
  main_requests: number;
  compactions: number;
  /** As the provider reported it, summed over the day's requests. */
  prompt_tokens: number;
}

/** `repo` null is the temporary workspaces. */
export interface ContextProject {
  repo: string | null;
  conversations: number;
  turns: number;
  main_requests: number;
  compactions: number;
  peak_prompt_tokens: number | null;
}

/** Applied by the server, over the whole range. */
export interface ContextInsightsFilters {
  q: string;
  repo: string | null;
  temporary: boolean;
  day: string | null;
}

export interface ConversationContext {
  thread_id: string;
  title: string | null;
  repo: string | null;
  archived: boolean;
  latest_job_id: string;
  turns: number;
  last_turn_at: string;
  runtimes: string[];
  models: string[];
  attempts: number;
  attempts_profiled: number;
  main_requests: number;
  peak_prompt_tokens: number | null;
  latest_prompt_tokens: number | null;
  context_window: number | null;
  compactions: number;
  /** Null when none was recorded. */
  usage: AdminUsageAggregate | null;
  composition: ContextComposition | null;
}

export interface ContextInsightsPage {
  period: UsageRange;
  generated_at: string;
  summary: {
    conversations: number;
    conversations_observed: number;
    main_requests: number;
    subagent_requests: number;
    compactions: number;
    peak_prompt_tokens: number | null;
    deleted_conversation_runs: number;
  };
  profiling: {
    pending_attempts: number;
    pending_capped: boolean;
    complete: boolean;
  };
  conversations: ConversationContext[];
  next_cursor: string | null;
  /** First page only; ignores the day filter. */
  activity: ContextActivityDay[] | null;
  /** First page only; ignores the project filter. */
  projects: ContextProject[] | null;
  /** First page only: every matching conversation's, summed. */
  composition: ContextComposition | null;
}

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
  const { q, repo, temporary, day } = options.filters ?? {};
  const path = withQuery(`${USAGE}/context`, {
    range: options.range,
    sort: options.sort,
    q: q?.trim(),
    repo,
    temporary: (!repo && temporary) || undefined,
    day,
    cursor: options.cursor,
    limit: options.limit,
  });
  return getJson(path, options.signal);
}
