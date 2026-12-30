import type { ApiSchemas } from '../generated';
import type { Sent } from '../sent';
import { getJsonOrNull } from '../request';

// A request's prompt size is what the CLI relayed from the provider; a composition is an estimate
// of stored text.

export type ContextPointApi = Sent<ApiSchemas['ContextPoint']>;

export type LatestContextApi = Sent<ApiSchemas['LatestContext']>;

export type ContextTurnApi = Sent<ApiSchemas['ContextTurn']>;

export type ContextEventKind = ApiSchemas['ContextEvent']['kind'];
export const CONTEXT_EVENT_KINDS: readonly ContextEventKind[] = [
  'injection',
  'compaction',
  'prune',
  'model_switch',
  'mode',
];

/** A compaction's `tokens` are the CLI's own count, an injection's an estimate from its length. */
export type ContextEventApi = Sent<ApiSchemas['ContextEvent']>;

/** An estimate that counts each recorded text once. */
export type RecordedContentApi = Sent<ApiSchemas['RecordedContent']>;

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

/** The schema leaves the CLI's own snapshot untyped; the client reads it as `NativeSnapshotApi`. */
export type RequestCompositionApi = Sent<Omit<ApiSchemas['RequestComposition'], 'native'>> & {
  native: NativeSnapshotApi | null;
};

/** A window of a text that a request carried. */
export type CarriedContentApi = Sent<ApiSchemas['CarriedContent']>;

/** What the request that `spanId` answers carried. */
export function getRequestComposition(
  jobId: string,
  spanId: string,
  signal?: AbortSignal,
): Promise<RequestCompositionApi | null> {
  return getJsonOrNull(
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/context/requests/${encodeURIComponent(spanId)}`,
    signal,
  );
}

/** What went into a span (`input`) or came out of it. */
export function getCarriedContent(
  jobId: string,
  { spanId, side }: { spanId: string; side: NonNullable<CompositionEntryApi['side']> },
  offset = 0,
): Promise<CarriedContentApi | null> {
  return getJsonOrNull(
    `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/context/content/${encodeURIComponent(spanId)}/${side}?offset=${offset}`,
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
