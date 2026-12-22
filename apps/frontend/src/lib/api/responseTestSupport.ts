import { vi } from 'vitest';
import { fetchWithAuth } from './client';

export function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

/** A stream that delivers `chunks` one read at a time, then ends. */
export function sseResponse(chunks: string[]): Response {
  const encoder = new TextEncoder();
  let index = 0;
  const stream = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (index >= chunks.length) {
        controller.close();
        return;
      }
      controller.enqueue(encoder.encode(chunks[index++]));
    },
  });
  return new Response(stream, {
    status: 200,
    headers: { 'Content-Type': 'text/event-stream' },
  });
}

/** One stored event of a job, as its stream sends it. */
export function frame(id: number, eventType: string, payload: Record<string, unknown>): string {
  const data = JSON.stringify({
    id,
    attempt_id: 1,
    seq: id,
    event_type: eventType,
    payload,
    created_at: null,
  });
  return `id: ${id}\nevent: ${eventType}\ndata: ${data}\n\n`;
}

export const FINISHED =
  'event: job_finished\ndata: {"state":"succeeded","published_pr_url":"u"}\n\n';

/** The last request made through a mocked `fetchWithAuth`, its JSON body parsed. */
export function lastCall() {
  const [path, init] = vi.mocked(fetchWithAuth).mock.calls.at(-1)!;
  return { path, init: init ?? {}, body: init?.body ? JSON.parse(String(init.body)) : undefined };
}
