// A slow request the server answers as an event stream when asked to (`_progress_answer.py` there):
// `progress` events, then one `answer` with the status and body the plain request would have had.

import { APIError } from '@/lib/utils/errors';
import { fetchWithAuth } from './client';
import { splitFrames, type SseFrame } from './sse';
import { watchConnection } from './streamWatchdog';

/** What `frame` holds; null for one that cannot be read, which is skipped. */
function parsed(frame: SseFrame): Record<string, unknown> | null {
  try {
    const data: unknown = JSON.parse(frame.data);
    return data && typeof data === 'object' ? (data as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

/** Every event of `body`, as it comes. */
async function* events(
  body: ReadableStream<Uint8Array>,
  connection: ReturnType<typeof watchConnection>,
): AsyncGenerator<{ event: string; data: Record<string, unknown> }> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  try {
    for (;;) {
      const { done, value } = await connection.read(reader);
      if (done) return;
      const { frames, rest } = splitFrames(buffer + decoder.decode(value, { stream: true }));
      buffer = rest;
      for (const frame of frames) {
        const data = parsed(frame);
        if (data) yield { event: frame.event, data };
      }
    }
  } finally {
    reader.releaseLock();
  }
}

function lost(cause?: unknown): APIError {
  const reason = cause instanceof Error ? cause.message : 'The answer ended early.';
  return new APIError('NETWORK_ERROR', reason);
}

/**
 * `fetchWithAuth`, telling `onProgress` what the server reports meanwhile. The response is the
 * request's own, also where the server streamed nothing. A stream that ends or goes quiet before
 * its answer is a `NETWORK_ERROR`, as a plain request whose connection was lost is; the work may
 * still be done.
 */
export async function fetchWithProgress(
  path: string,
  init: RequestInit,
  onProgress: (data: Record<string, unknown>) => void,
): Promise<Response> {
  const connection = watchConnection();
  try {
    const headers = new Headers(init.headers);
    headers.set('Accept', 'text/event-stream');
    const resp = await fetchWithAuth(path, { ...init, headers, signal: connection.signal });
    const streamed = resp.headers.get('Content-Type')?.startsWith('text/event-stream');
    if (!streamed || !resp.body) return resp;
    try {
      for await (const { event, data } of events(resp.body, connection)) {
        if (event === 'progress') onProgress(data);
        else if (event === 'answer' && typeof data.status === 'number') {
          // JSON as the plain one is, which tells it from an edge proxy's own page.
          return new Response(JSON.stringify(data.body), {
            status: data.status,
            headers: { 'Content-Type': 'application/json' },
          });
        }
      }
    } catch (cause) {
      throw lost(cause);
    }
    throw lost();
  } finally {
    connection.close();
  }
}
