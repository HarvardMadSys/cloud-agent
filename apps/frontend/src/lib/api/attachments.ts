// Uploads are staged before the job exists, so the transfer happens while the user types; the
// control plane collects any that no job claims. Bytes travel as base64 because the control plane
// has no binary surface.

import { jsonRequest, requestJson, requestOk } from './request';

export interface AttachmentApi {
  id: number;
}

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

/** `relativePath` keeps a directory upload's own structure under `/uploads`. */
export async function uploadAttachment(file: File, relativePath?: string): Promise<AttachmentApi> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  return requestJson(
    PATH,
    jsonRequest('POST', {
      path: relativePath || file.name,
      content_base64: toBase64(bytes),
      content_type: file.type || 'application/octet-stream',
    }),
  );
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
