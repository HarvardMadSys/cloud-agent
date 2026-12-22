// Kept out of `client.ts` so that a test that replaces `fetchWithAuth` there reaches the requests
// made here too.

import { APIError } from '@/lib/utils/errors';

import { fetchWithAuth, jsonOrThrow } from './client';

export async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  return jsonOrThrow<T>(await fetchWithAuth(path, init));
}

export function getJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  return requestJson<T>(path, { signal, cache: 'no-store' });
}

/** `getJson`, or null for a 404. */
export async function getJsonOrNull<T>(path: string, signal?: AbortSignal): Promise<T | null> {
  const resp = await fetchWithAuth(path, { signal, cache: 'no-store' });
  return resp.status === 404 ? null : jsonOrThrow<T>(resp);
}

export function jsonRequest(method: string, body: unknown, signal?: AbortSignal): RequestInit {
  return {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    ...(signal ? { signal } : {}),
  };
}

export async function requestOk(path: string, init: RequestInit): Promise<void> {
  await expectOk(await fetchWithAuth(path, init));
}

/** Succeed on any successful answer without reading its body. */
export async function expectOk(resp: Response): Promise<void> {
  if (!resp.ok) await jsonOrThrow<never>(resp);
}

type QueryValue = string | number | boolean | null | undefined;

/** `path` with each of `params` that is set, an array once per item. */
export function withQuery(path: string, params: Record<string, QueryValue | string[]>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    for (const item of Array.isArray(value) ? value : [value]) {
      if (item !== undefined && item !== null && item !== '') query.append(key, String(item));
    }
  }
  return query.size ? `${path}?${query}` : path;
}

/**
 * `jsonOrThrow`, adding to the error's `details` the fields that `pick` takes from the refusal's
 * body.
 */
export async function jsonOrThrowKeeping<T, B = unknown>(
  resp: Response,
  pick: (body: B) => Record<string, unknown> | undefined,
): Promise<T> {
  if (resp.ok) return resp.json() as Promise<T>;
  // JSON never parses to `undefined`, so it marks a body that was not JSON.
  const body: B | undefined = await resp
    .clone()
    .json()
    .catch(() => undefined);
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
