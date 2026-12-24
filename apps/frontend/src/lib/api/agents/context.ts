import type { ApiSchemas } from '../generated';
import type { Sent } from '../sent';
import { getJsonOrNull } from '../request';

// A request's prompt size is what the CLI relayed from the provider; a composition is an estimate
// of stored text.

export type ContextSupport = ApiSchemas['EventCapability']['support'];

export type ContextPointApi = Sent<ApiSchemas['ContextPoint']>;

export type LatestContextApi = Sent<ApiSchemas['LatestContext']>;

export type ContextTurnApi = Sent<ApiSchemas['ContextTurn']>;

export type ContextCompactionApi = Sent<ApiSchemas['ContextCompaction']>;

export type ContextEventKind = ApiSchemas['ContextEvent']['kind'];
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
export type ContextEventApi = Sent<ApiSchemas['ContextEvent']>;

export type EventCapabilityApi = Sent<ApiSchemas['EventCapability']>;

/** The conversation's tokens two ways, never added together. */
export type SessionTokensApi = Sent<ApiSchemas['SessionTokens']>;

export type TimingKind = ApiSchemas['TimingSegment']['kind'];

export type ThreadTimingApi = Sent<ApiSchemas['ThreadTiming']>;

export type DnaBandsApi = Sent<ApiSchemas['DnaBands']>;

/** The server counts every kind, one with no events as 0. */
export type ThreadContextApi = Sent<Omit<ApiSchemas['ThreadContextView'], 'event_counts'>> & {
  event_counts: Record<ContextEventKind, number>;
};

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

export type CompositionEntryApi = Sent<ApiSchemas['CompositionEntry']>;

export type CompositionCategoryApi = Sent<ApiSchemas['CompositionCategory']>;

export type ReconstructedCompositionApi = Sent<ApiSchemas['ReconstructedComposition']>;

/**
 * What the request's attempt sent ahead of the conversation, by size only (estimates); absent when
 * the meter measured none.
 */
export type MeasuredPrefixApi = Sent<ApiSchemas['MeasuredPrefix']>;

/**
 * What the platform wrapped the prompts in (memories, skills, file paths), by category; the text is
 * not stored.
 */
export type PlatformContextApi = Sent<ApiSchemas['PlatformContext']>;

/** The schema leaves the CLI's own snapshot untyped; the client reads it as `NativeSnapshotApi`. */
export type RequestCompositionApi = Sent<Omit<ApiSchemas['RequestComposition'], 'native'>> & {
  native: NativeSnapshotApi | null;
};

export type EventContentApi = Sent<ApiSchemas['EventContent']>;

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
