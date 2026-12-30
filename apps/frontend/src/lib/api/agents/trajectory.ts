// A conversation's trajectory: its history, what a running turn's log gains, and the log itself.

import type { AttemptHead, AttemptLog, TrajectoryRecord } from './spans';
import { APIError } from '@/lib/utils/errors';
import { fetchWithAuth, jsonOrThrow } from '../client';
import type { ApiSchemas } from '../generated';
import { pause, reconnectDelay, retryAfterMs, StreamRefusedError } from '../reconnect';
import { requestJson, withQuery } from '../request';
import { splitFrames, type SseFrame } from '../sse';
import { watchConnection } from '../streamWatchdog';
import type { AgentJobApiState } from './jobs';
import {
  reportJobStreamClosed,
  reportJobStreamEvent,
  reportJobStreamOpened,
} from './streamActivity';

/** The newest attempts first, each with its oldest spans first. */
export interface TrajectoryPage {
  attempts: AttemptLog[];
  /** What the next page is asked for with. Null: there is none. */
  next: string | null;
}

const turnPath = (jobId: string) => `/v1/turns/${encodeURIComponent(jobId)}`;

/** A page of what was done in the conversation that `jobId` is a turn of. */
export function readTrajectoryPage(
  jobId: string,
  {
    after = 0,
    before = null,
    signal,
  }: {
    /** Only attempts with a higher id. */
    after?: number;
    /** The `next` of the page before. */
    before?: string | null;
    signal?: AbortSignal;
  } = {},
): Promise<TrajectoryPage> {
  const path = withQuery(`/v1/tasks/${encodeURIComponent(jobId)}/trajectory`, {
    after: after || null,
    before,
  });
  return requestJson(path, { signal });
}

/** All that was done in the conversation in attempts with a higher id than `after`. */
export async function readTrajectory(
  jobId: string,
  {
    after = 0,
    first,
    signal,
    onRead,
    pages = Infinity,
    room,
  }: {
    after?: number;
    /** The first page, already being read. Read again here if that fails. */
    first?: Promise<TrajectoryPage>;
    signal?: AbortSignal;
    /** The attempts of each page as it comes, the last as far as it has been read. */
    onRead?: (attempts: AttemptLog[]) => void;
    /** Give up when there are more. */
    pages?: number;
    /** Waited for before each page after the first. */
    room?: () => Promise<void>;
  } = {},
): Promise<AttemptLog[] | null> {
  const read: AttemptLog[] = [];
  let before: string | null = null;
  for (let left = pages; left > 0; left -= 1) {
    if (before !== null) await room?.();
    const ask = () => {
      signal?.throwIfAborted();
      return readTrajectoryPage(jobId, { after, before, signal });
    };
    const page: TrajectoryPage = await (first && before === null ? first.catch(ask) : ask());
    signal?.throwIfAborted();
    const attempts = [...page.attempts];
    // An attempt too large for a page goes on at the top of the next one.
    if (attempts.length > 0 && attempts[0].attempt_id === read.at(-1)?.attempt_id) {
      const begun = read.pop()!;
      attempts[0] = { ...attempts[0], spans: [...begun.spans, ...attempts[0].spans] };
    }
    read.push(...attempts);
    if (attempts.length > 0) onRead?.(attempts);
    if (page.next === null) return read;
    before = page.next;
  }
  return null;
}

export interface AttemptRecords {
  records: TrajectoryRecord[];
  /** Whether the log has all that was stored of the attempt. */
  whole: boolean;
}

/** The log of one attempt as it is stored, or only the records of `spans`. */
export async function readAttemptRecords(
  jobId: string,
  attemptId: number,
  { spans = [], signal }: { spans?: readonly number[]; signal?: AbortSignal } = {},
): Promise<AttemptRecords> {
  const records: TrajectoryRecord[] = [];
  for (;;) {
    const path = withQuery(`${turnPath(jobId)}/attempts/${attemptId}/records`, {
      span: spans.map(String),
      after: records.at(-1)?.seq,
    });
    const page = await requestJson<ApiSchemas['AgentAttemptRecords']>(path, { signal });
    records.push(...page.records);
    if (!page.has_more || page.records.length === 0) return { records, whole: page.whole };
  }
}

/** How a turn stands once every record so far was sent. */
export interface StreamedTurn {
  state: AgentJobApiState;
  current_attempt_id: number | null;
  waiting_for_sign_in: boolean;
  published_pr_url: string | null;
}

const OVER: ReadonlySet<AgentJobApiState> = new Set(['succeeded', 'failed', 'cancelled']);

export interface TurnStreamListener {
  /** An attempt began, or stands differently. It comes before the attempt's first record. */
  onAttempt: (attempt: AttemptHead) => void;
  onRecord: (record: TrajectoryRecord) => void;
  /** The stream ends after a turn that is over. */
  onTurn: (turn: StreamedTurn) => void;
  /** A connection was accepted, before any of its frames. */
  onOpen?: () => void;
  /**
   * The connection dropped and the stream reconnects, or the failure it returns on: no answer, or a
   * `StreamRefusedError`.
   */
  onError?: (error: unknown) => void;
}

/** Tells `listener` what one frame says. Whether the turn is over. */
function tell(listener: TurnStreamListener, event: string, said: unknown): boolean {
  if (event === 'attempt') listener.onAttempt(said as AttemptHead);
  if (event === 'record') listener.onRecord(said as TrajectoryRecord);
  if (event !== 'turn') return false;
  const turn = said as StreamedTurn;
  listener.onTurn(turn);
  return OVER.has(turn.state);
}

function saidBy({ data }: SseFrame): unknown {
  try {
    return JSON.parse(data);
  } catch {
    // Losing one unparsable frame beats losing the rest of the turn.
    return undefined;
  }
}

/**
 * What the turn's log gains after the place `after`, until the turn is over. The server ends each
 * stream within 15 minutes, so one that ends goes on from its last record.
 */
export async function streamTurn(
  jobId: string,
  { after, signal, ...listener }: TurnStreamListener & { after: string; signal?: AbortSignal },
): Promise<void> {
  let place = after;
  // An empty or repeatedly failing stream must not create a reconnect storm; a new record restores
  // the short wait.
  let failures = 0;
  while (!signal?.aborted) {
    const connection = watchConnection(signal);
    let answer: Response;
    try {
      answer = await fetchWithAuth(`${turnPath(jobId)}/trajectory/stream?after=${place}`, {
        headers: { Accept: 'text/event-stream' },
        signal: connection.signal,
      });
    } catch (error) {
      connection.close();
      if (!signal?.aborted) listener.onError?.(error);
      return;
    }
    if (!answer.ok || !answer.body) {
      connection.close();
      // Whoever opened the stream decides when to open it again.
      await jsonOrThrow(answer).catch((error: unknown) =>
        listener.onError?.(
          error instanceof APIError ? new StreamRefusedError(error, retryAfterMs(answer)) : error,
        ),
      );
      return;
    }
    listener.onOpen?.();
    reportJobStreamOpened(jobId);
    const reader = answer.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    try {
      for (;;) {
        const { done, value } = await connection.read(reader);
        if (done) break;
        const { frames, rest } = splitFrames(buffer + decoder.decode(value, { stream: true }));
        buffer = rest;
        for (const frame of frames) {
          const said = saidBy(frame);
          if (said === undefined) continue;
          if (tell(listener, frame.event, said)) return;
          if (frame.id === undefined) continue;
          place = frame.id;
          failures = 0;
          reportJobStreamEvent(jobId);
        }
      }
    } catch (error) {
      if (signal?.aborted) return;
      listener.onError?.(error);
    } finally {
      connection.close();
      reportJobStreamClosed(jobId);
      // An abort or a failure may already have ended the body.
      await reader.cancel().catch(() => undefined);
      reader.releaseLock();
    }
    await pause(reconnectDelay(Math.min(100 * 2 ** failures, 5_000)), signal);
    failures = Math.min(failures + 1, 6);
  }
}
