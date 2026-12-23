import { getJsonOrNull } from '../request';

// A request's prompt size is what the CLI relayed from the provider; a composition is an estimate
// of stored text.

export type ContextSupport = 'reported' | 'partly_reported' | 'not_reported';

export interface ContextPointApi {
  index: number;
  job_id: string;
  turn_no: number;
  attempt_id: number;
  seq: number;
  event_id: number | null;
  at: string | null;
  /** The request's whole input; null when the endpoint reported no size. */
  prompt_tokens: number | null;
  cache_read_tokens: number | null;
  cache_write_tokens: number | null;
  uncached_input_tokens: number | null;
  output_tokens: number | null;
  context_window: number | null;
  model: string | null;
  delta_tokens: number | null;
  after_compaction: boolean;
  /** Recorded content before this request by `category_keys` (estimate); null when not kept. */
  categories?: number[] | null;
  step_ms?: number | null;
}

export interface LatestContextApi {
  point: ContextPointApi;
  compacted_after: boolean;
  turn_active: boolean;
}

export interface ContextTurnApi {
  state: string | null;
  requests: number;
}

export interface ContextCompactionApi {
  job_id: string;
  turn_no: number;
  attempt_id: number;
  seq: number;
  event_id: number | null;
  at: string | null;
  source: string;
  trigger: string | null;
  pre_tokens: number | null;
  post_tokens: number | null;
  completed: boolean | null;
  observed_before: number | null;
  observed_after: number | null;
}

interface ContextCoverageApi {
  attempts_observed: number;
  main_requests: number;
  subagent_requests: number;
}

export type ContextEventKind = 'injection' | 'compaction' | 'prune' | 'model_switch' | 'mode';
export const CONTEXT_EVENT_KINDS: readonly ContextEventKind[] = [
  'injection',
  'compaction',
  'prune',
  'model_switch',
  'mode',
];

/**
 * A compaction's sizes are the CLI's (`tokens_basis` `cli`), an injection's an estimate from its
 * characters.
 */
export interface ContextEventApi {
  kind: ContextEventKind;
  source: string;
  label: string | null;
  names: string[];
  items: number | null;
  job_id: string;
  turn_no: number;
  attempt_id: number | null;
  seq: number | null;
  event_id: number | null;
  at: string | null;
  chars: number | null;
  tokens: number | null;
  tokens_basis: 'cli' | 'estimate' | null;
  before_tokens: number | null;
  after_tokens: number | null;
  from_value: string | null;
  to_value: string | null;
  /** From an attempt a retry replaced: listed, not counted. */
  superseded: boolean;
  /** From a Fork's copy of its source's turn. */
  copied: boolean;
}

export interface EventCapabilityApi {
  runtime: string;
  kind: ContextEventKind;
  support: ContextSupport;
  reason: string | null;
}

/** The conversation's tokens two ways, never added together. */
export interface SessionTokensApi {
  recorded: { key: string; tokens: number; items: number }[];
  recorded_total: number;
  not_recorded: string[];
  turns_read: number;
  turns: number;
  truncated: boolean;
}

export type TimingKind = 'reasoning' | 'text' | 'toolarg' | 'tools' | 'unsplit';

export interface ThreadTimingApi {
  active_ms: number;
  totals: Record<TimingKind, number>;
  executions: number;
  tool_calls: number;
  tool_calls_unpaired: number;
  blocks: Record<string, number>;
  segments: { kind: TimingKind; start_ms: number; end_ms: number }[];
  segments_merged: boolean;
}

export interface DnaBandsApi {
  requests: {
    index: number;
    items: [string, string, number][];
    folded_tokens: number;
  }[];
}

export interface ThreadContextApi {
  generated_at: string;
  latest: LatestContextApi | null;
  peak: ContextPointApi | null;
  turns: ContextTurnApi[];
  requests: ContextPointApi[];
  compactions: ContextCompactionApi[];
  coverage: ContextCoverageApi;
  category_keys: string[];
  tokens: SessionTokensApi | null;
  events: ContextEventApi[];
  event_counts: Record<ContextEventKind, number>;
  events_omitted: number;
  event_capabilities: EventCapabilityApi[];
}

/** Null when the conversation is not the caller's. */
export function getAgentThreadContext(
  jobId: string,
  signal?: AbortSignal,
): Promise<ThreadContextApi | null> {
  return getJsonOrNull(`/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/context`, signal);
}

export interface NativeSnapshotCategoryApi {
  key: string;
  tokens: number | null;
  entries?: number;
  /** False: the CLI does not expose this category, so its size is unknown. */
  exposed: boolean;
}

export interface NativeSnapshotEntryApi {
  category: string;
  label: string;
  source?: string;
  tokens: number | null;
  preview?: string;
}

export interface NativeSnapshotApi {
  status: string;
  /** `names_only`: named, never sized; otherwise an estimate from text. */
  token_basis?: string;
  categories?: NativeSnapshotCategoryApi[];
  entries?: NativeSnapshotEntryApi[];
  entries_omitted?: number;
  mcp_servers?: { name: string; status: string | null }[];
}

export interface CompositionEntryApi {
  category: string;
  label: string;
  event_id: number | null;
  job_id: string;
  turn_no: number;
  tokens: number;
  truncated: boolean;
  preview: string;
}

export interface CompositionCategoryApi {
  key: string;
  entries: number;
  chars: number;
  tokens: number;
  truncated_entries: number;
}

export interface ReconstructedCompositionApi {
  categories: CompositionCategoryApi[];
  entries: CompositionEntryApi[];
  entries_omitted: number;
  boundary: {
    turn_no: number;
  } | null;
  excluded: Record<string, number>;
  copied_turns: number;
  events_capped: boolean;
}

/**
 * What the request's attempt sent ahead of the conversation, by size only (estimates); absent when
 * the meter measured none.
 */
export interface MeasuredPrefixApi {
  system_chars: number;
  system_tokens: number;
  system_parts: number;
  tool_count: number;
  tool_tokens: number;
  tools: { label: string; tokens: number }[];
  tools_omitted: number;
  /** Prefixes of the attempt's other requests: delegated agents', a title's. */
  other_prefixes: number;
}

/**
 * What the platform wrapped the prompts in (memories, skills, file paths), by category; the text is
 * not stored.
 */
export interface PlatformContextApi {
  key: 'inject' | 'skill';
  tokens: number;
}

export interface RequestCompositionApi {
  request: ContextPointApi;
  runtime: string | null;
  native: NativeSnapshotApi | null;
  /** Read as the turn started: later requests and compactions are not in it. */
  native_relation: {
    requests_before: number;
    compacted_since: boolean;
  } | null;
  native_status: string;
  prefix?: MeasuredPrefixApi | null;
  platform?: PlatformContextApi[];
  reconstructed: ReconstructedCompositionApi;
}

export interface EventContentApi {
  offset: number;
  text: string;
  total_chars: number;
  truncated: boolean;
  next_offset: number | null;
}

export function getRequestComposition(
  jobId: string,
  eventId: number,
  signal?: AbortSignal,
): Promise<RequestCompositionApi | null> {
  return getJsonOrNull(
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/context/requests/${eventId}`,
    signal,
  );
}

export function getEventContent(
  jobId: string,
  eventId: number,
  offset = 0,
): Promise<EventContentApi | null> {
  return getJsonOrNull(
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/context/content/${eventId}?offset=${offset}`,
  );
}

export function getThreadContextTiming(
  jobId: string,
  signal?: AbortSignal,
): Promise<ThreadTimingApi | null> {
  return getJsonOrNull(`/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/context/timing`, signal);
}

export function getThreadContextDna(
  jobId: string,
  from: number,
  to: number,
  signal?: AbortSignal,
): Promise<DnaBandsApi | null> {
  return getJsonOrNull(
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/context/dna?from=${from}&to=${to}`,
    signal,
  );
}
