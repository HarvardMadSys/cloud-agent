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

/** One record of a turn's log, as its stream sends it: by default, text that a span gained. */
export function recordFrame(seq: number, fields: Record<string, unknown> = {}): string {
  const record = { record: 'grow', attempt_id: 1, seq, no: 1, text: 'more', ...fields };
  return `id: ${record.attempt_id}.${seq}\nevent: record\ndata: ${JSON.stringify(record)}\n\n`;
}

/** How the turn stands, as its stream sends it. */
export function turnFrame(state: string, fields: Record<string, unknown> = {}): string {
  const turn = {
    state,
    current_attempt_id: 1,
    waiting_for_sign_in: false,
    published_pr_url: null,
    ...fields,
  };
  return `event: turn\ndata: ${JSON.stringify(turn)}\n\n`;
}

export const FINISHED = turnFrame('succeeded');

/** The last request made through a mocked `fetchWithAuth`, its JSON body parsed. */
export function lastCall() {
  const [path, init] = vi.mocked(fetchWithAuth).mock.calls.at(-1)!;
  return { path, init: init ?? {}, body: init?.body ? JSON.parse(String(init.body)) : undefined };
}
