// The request shapes the API modules repeat: a GET read as JSON, a JSON body,
// an answer whose body is not read, and a refusal whose extra fields a caller
// needs.
//
// These live beside `client.ts`, not in it, and call it through its exports.
// A test that replaces `fetchWithAuth` in './client' with `vi.mock` or
// `vi.spyOn` then reaches the requests made here too; a helper defined inside
// client.ts would call the original.

import { config } from '@/config/env';
import { APIError } from '@/lib/utils/errors';

import { fetchWithAuth, jsonOrThrow } from './client';

/** GET `path` from the API, uncached, and read the answer as JSON. */
export async function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  return jsonOrThrow<T>(await fetchWithAuth(config.apiBase, path, { signal, cache: 'no-store' }));
}

/** A request that sends `body` as JSON; `signal` is included only when given. */
export function jsonRequest(method: string, body: unknown, signal?: AbortSignal): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    ...(signal ? { signal } : {}),
  };
}

/** Succeed on any successful answer without reading its body; otherwise raise the API's error. */
export async function expectOk(resp: Response): Promise<void> {
  if (!resp.ok) await jsonOrThrow<never>(resp);
}

/**
 * `jsonOrThrow`, keeping fields a refusal adds that the shared parser drops.
 *
 * `pick` is given the refusal's body as parsed, typed `B` by the caller and
 * not checked, and returns the fields to add to the error's `details`, or
 * `undefined` to add none. It runs only when the body is JSON and the error is
 * an `APIError`. A body that is not JSON is left to `jsonOrThrow`, which
 * classifies it by status.
 */
export async function jsonOrThrowKeeping<T, B = unknown>(
  resp: Response,
  pick: (body: B) => Record<string, unknown> | undefined,
): Promise<T> {
  if (resp.ok) return resp.json() as Promise<T>;
  // JSON never parses to `undefined`, so it marks a body that was not JSON.
  let body: B | undefined;
  try {
    body = (await resp.clone().json()) as B;
  } catch {
    // Not JSON: jsonOrThrow classifies it by status.
  }
  try {
    return await jsonOrThrow<T>(resp);
  } catch (cause) {
    if (cause instanceof APIError && body !== undefined) {
      const kept = pick(body);
      if (kept) cause.details = { ...(cause.details ?? {}), ...kept };
    }
    throw cause;
  }
}
