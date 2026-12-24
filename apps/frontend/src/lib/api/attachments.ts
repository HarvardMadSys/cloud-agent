// Uploads are staged before the job exists, so the transfer happens while the user types; the
// control plane collects any that no job claims. Bytes travel as base64 because the control plane
// has no binary surface.

import { APIError, worded } from '@/lib/utils/errors';
import { fetchWithAuth, jsonOrThrow } from './client';
import type { ApiSchemas } from './generated';
import { pause, reconnectDelay, retryAfterMs } from './reconnect';
import { jsonRequest, requestOk } from './request';

/** The client keeps only the id: it already has the file's name and size. */
export type AttachmentApi = Pick<ApiSchemas['AttachmentView'], 'id'>;

const PATH = '/v1/agent/uploads';

/** `String.fromCharCode(...bytes)` throws on a multi-megabyte file: engines cap argument counts. */
function toBase64(bytes: Uint8Array): string {
  const CHUNK = 0x8000;
  let binary = '';
  for (let at = 0; at < bytes.length; at += CHUNK) {
    binary += String.fromCharCode(...bytes.subarray(at, at + CHUNK));
  }
  return btoa(binary);
}

// The API reads two uploads at a time, so more would only wait there with their files in memory.
const SENT_AT_ONCE = 2;
let sending = 0;
const waiting: (() => void)[] = [];

/** Run `task` once fewer than `SENT_AT_ONCE` others are running, in the order of the calls. */
async function inTurn<T>(task: () => Promise<T>): Promise<T> {
  if (sending < SENT_AT_ONCE) sending += 1;
  else await new Promise<void>((resolve) => waiting.push(resolve));
  try {
    return await task();
  } finally {
    // The next one takes this place over.
    const next = waiting.shift();
    if (next) next();
    else sending -= 1;
  }
}

// The API answers 503 `busy` before it reads the file, so sending it again cannot store it twice.
const BUSY_RETRIES = 3;
const BUSY_RETRY_MS = 4_000;

async function sendUpload(body: object, wanted: () => boolean): Promise<AttachmentApi> {
  for (let refusals = 0; ; refusals += 1) {
    if (!wanted()) throw new DOMException('The file was removed.', 'AbortError');
    const resp = await fetchWithAuth(PATH, jsonRequest('POST', body));
    try {
      return await jsonOrThrow<AttachmentApi>(resp);
    } catch (cause) {
      const busy = cause instanceof APIError && cause.code === 'busy';
      if (!busy || refusals >= BUSY_RETRIES) throw cause;
      await pause(reconnectDelay(BUSY_RETRY_MS, retryAfterMs(resp)));
    }
  }
}

/**
 * Uploads take turns, two at a time. One whose file is no longer `wanted` when its turn comes is
 * not sent. `relativePath` keeps a directory upload's own structure under `/uploads`.
 */
export function uploadAttachment(
  file: File,
  relativePath: string,
  wanted: () => boolean,
): Promise<AttachmentApi> {
  return inTurn(async () => {
    const bytes = new Uint8Array(await file.arrayBuffer());
    return sendUpload(
      {
        path: relativePath,
        content_base64: toBase64(bytes),
        content_type: file.type || 'application/octet-stream',
      },
      wanted,
    );
  }).catch(worded({ busy: 'attach.errorBusy' }));
}

/** `keepalive` lets the request outlive a page that is being closed. */
export async function deleteAttachment(
  id: number,
  options: { keepalive?: boolean } = {},
): Promise<void> {
  await requestOk(`${PATH}/${id}`, {
    method: 'DELETE',
    ...(options.keepalive ? { keepalive: true } : {}),
  });
}
