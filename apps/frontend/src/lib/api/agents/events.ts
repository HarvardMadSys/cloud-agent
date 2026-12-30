// The control plane ends each owner stream within 15 minutes, so a job outliving a connection is
// normal: streams resume from the last event id.
import {
  reportJobStreamClosed,
  reportJobStreamEvent,
  reportJobStreamOpened,
} from './streamActivity';
import { fetchWithAuth, jsonOrThrow } from '../client';
import type { ApiSchemas } from '../generated';
import { requestJson } from '../request';
import type { Sent } from '../sent';
import { pause, reconnectDelay, retryAfterMs, StreamRefusedError } from '../reconnect';
import { splitFrames } from '../sse';
import { watchConnection } from '../streamWatchdog';
import { APIError } from '@/lib/utils/errors';

/** A stream frame's data carries every field too. */
export type AgentJobEventApi = Sent<ApiSchemas['AgentJobEvent']>;

export type AgentThreadEventApi = Sent<ApiSchemas['AgentThreadEvent']>;

/** The most events in one page of a log. */
export const EVENTS_PAGE = 1000;

export type AgentThreadEventsPage = Sent<ApiSchemas['AgentThreadEventsResponse']>;

/** Whether no event follows the page that was read after event `after`. */
export function endsEvents(page: AgentThreadEventsPage, after = 0): boolean {
  return !page.has_more || page.next_cursor <= after;
}

/**
 * A page of the conversation's log. Without `whole` it lacks the streamed pieces of answers whose
 * complete message is in it, which change nothing that is drawn but the lists of stored records.
 */
export async function listAgentThreadEvents(
  jobId: string,
  after = 0,
  signal?: AbortSignal,
  whole = false,
): Promise<AgentThreadEventsPage> {
  const path = `/v1/agent/jobs/${encodeURIComponent(jobId)}/thread/events?after=${after}&limit=${EVENTS_PAGE}${whole ? '' : '&replaced_pieces=false'}`;
  return signal ? requestJson(path, { signal }) : requestJson(path);
}

export async function listAllAgentThreadEvents(
  jobId: string,
  {
    after = 0,
    signal,
    onPage,
    first,
    whole = true,
  }: {
    /** The caller already holds the thread up to this event id. */
    after?: number;
    /** The page after `after`, already being read. Read again here if that fails. */
    first?: Promise<AgentThreadEventsPage>;
    signal?: AbortSignal;
    /** As for `listAgentThreadEvents`. */
    whole?: boolean;
    /** In ascending id order. */
    onPage?: (page: AgentThreadEventApi[]) => void;
  } = {},
): Promise<AgentThreadEventApi[]> {
  const events: AgentThreadEventApi[] = [];
  let cursor = after;
  let ahead = first;
  for (;;) {
    signal?.throwIfAborted();
    const read = () => listAgentThreadEvents(jobId, cursor, signal, whole);
    const page = await (ahead ? ahead.catch(read) : read());
    ahead = undefined;
    signal?.throwIfAborted();
    events.push(...page.events);
    if (page.events.length) onPage?.(page.events);
    if (endsEvents(page, cursor)) return events;
    cursor = page.next_cursor;
  }
}

export interface StreamAgentJobOptions {
  onEvent: (event: AgentJobEventApi) => void;
  onFinished?: (info: { state: string; published_pr_url: string | null }) => void;
  /**
   * The connection dropped and the stream reconnects, or the failure it returns on: no answer, or a
   * `StreamRefusedError`.
   */
  onError?: (error: unknown) => void;
  /** A connection was accepted, before any of its frames. */
  onOpen?: () => void;
  lastEventId?: number;
  signal?: AbortSignal;
}

export async function streamAgentJob(jobId: string, opts: StreamAgentJobOptions): Promise<void> {
  let cursor = opts.lastEventId ?? 0;
  let finished = false;
  let reconnectAttempts = 0;

  // An empty or repeatedly failing stream must not create a reconnect storm; new events restore the
  // short delay.
  const waitToReconnect = () => {
    const delayMs = reconnectDelay(Math.min(100 * 2 ** reconnectAttempts, 5_000));
    reconnectAttempts = Math.min(reconnectAttempts + 1, 6);
    return pause(delayMs, opts.signal);
  };

  while (!finished) {
    if (opts.signal?.aborted) return;

    const connection = watchConnection(opts.signal);
    let resp: Response;
    try {
      resp = await fetchWithAuth(
        `/v1/agent/jobs/${encodeURIComponent(jobId)}/stream?after=${cursor}`,
        { headers: { Accept: 'text/event-stream' }, signal: connection.signal },
      );
    } catch (err) {
      connection.close();
      if (opts.signal?.aborted) return;
      opts.onError?.(err);
      return;
    }

    if (!resp.ok || !resp.body) {
      connection.close();
      // Whoever opened the stream decides when to open it again.
      await jsonOrThrow(resp).catch((err: unknown) =>
        opts.onError?.(
          err instanceof APIError ? new StreamRefusedError(err, retryAfterMs(resp)) : err,
        ),
      );
      return;
    }
    opts.onOpen?.();

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    reportJobStreamOpened(jobId);

    try {
      while (true) {
        const { done, value } = await connection.read(reader);
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        const { frames, rest } = splitFrames(buffer);
        buffer = rest;
        for (const frame of frames) {
          if (frame.event === 'job_finished') {
            finished = true;
            try {
              opts.onFinished?.(JSON.parse(frame.data));
            } catch {
              opts.onFinished?.({ state: 'unknown', published_pr_url: null });
            }
            return;
          }

          try {
            const parsed = JSON.parse(frame.data) as AgentJobEventApi;
            const nextCursor = frame.id ?? parsed.id ?? cursor;
            if (nextCursor > cursor) reconnectAttempts = 0;
            cursor = nextCursor;
            opts.onEvent(parsed);
            reportJobStreamEvent(jobId);
          } catch {
            // Losing one unparsable frame beats losing the rest of the job.
          }
        }
      }
    } catch (err) {
      if (opts.signal?.aborted) return;
      opts.onError?.(err);
    } finally {
      connection.close();
      reportJobStreamClosed(jobId);
      try {
        await reader.cancel();
      } catch {
        // Abort and network failures may already have errored the body.
      }
      reader.releaseLock();
    }

    if (!finished) await waitToReconnect();
  }
}
