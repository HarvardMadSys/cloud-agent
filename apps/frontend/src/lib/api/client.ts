import { agentApiBase } from '@/config/env';
import { APIError, httpStatusToErrorCode } from '@/lib/utils/errors';

import { noteBrokenAnswer, noteOpeningRead } from './openingReads';
import { pause, reconnectDelay, retryAfterMs } from './reconnect';
import { isAnswer, readAnswered } from './serverReach';

export const AUTH_EXPIRED_EVENT = 'cloud-agent:auth-expired';
/** The API refused a request pinned to an account the browser left. */
export const ACCOUNT_SWITCHED_EVENT = 'cloud-agent:account-switched';
/** A request of the admin console is being sent; the event's `detail` is an `AdminRequest`. */
export const ADMIN_REQUEST_EVENT = 'cloud-agent:admin-request';

export interface AdminRequest {
  answer: Promise<Response>;
  /** Whether it may change what an admin page shows. */
  changes: boolean;
}

// Every request names the account this tab shows, and the API refuses (409 `account_switched`) once
// the browser's active account is another: a tab left on one account never acts as the next one.
let pinnedAccount: string | null = null;

export function pinAccount(accountId: string | null): void {
  pinnedAccount = accountId;
}

// Only a request with no response at all is a NETWORK_ERROR; an answered one is classified by its
// status.
export async function safeFetch(input: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(input, init);
  } catch (err) {
    if (err instanceof APIError) throw err;
    // Callers ignore an intentional abort.
    if (err instanceof Error && err.name === 'AbortError') throw err;
    const message = err instanceof Error ? err.message : 'Network request failed';
    throw new APIError('NETWORK_ERROR', message);
  }
}

function notifyAuthExpired(): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
  }
}

// A 429 on a read is waited out here, not shown: opening several tasks quickly can pass a proxy's
// per-client request limit, which clears within seconds. The wait is shared by every read in the
// tab: once one is refused, the others hold until `limitedUntil` and leave spread over
// `RATE_LIMIT_SPREAD_MS`, since sending them at once would pass the limit again. The exception is
// `too_many_downloads`: the account's other downloads may take minutes, so that refusal is shown at
// once and holds nothing. Writes are never repeated: a refused write may be one the service counts
// on purpose (`queued_turn_limit`). The streams keep their own schedule (`reconnect.ts`).
export const RATE_LIMIT_RETRIES = 4;
export const RATE_LIMIT_MIN_MS = 1_000;
export const RATE_LIMIT_MAX_MS = 8_000;
export const RATE_LIMIT_RETRY_AFTER_MAX_MS = 10_000;
export const RATE_LIMIT_SPREAD_MS = 500;

let limitedUntil = 0;

/** For tests. */
export function resetRateLimitHold(): void {
  limitedUntil = 0;
}

function isRead(init: RequestInit): boolean {
  return ['GET', 'HEAD'].includes((init.method ?? 'GET').toUpperCase());
}

/** A read that is not a stream: safe to send again, and not long-lived. */
function isPlainRead(init: RequestInit): boolean {
  if (!isRead(init)) return false;
  return !/text\/event-stream/i.test(new Headers(init.headers).get('Accept') ?? '');
}

const ADMIN = /^\/(v1\/)?admin\//;
/** Sent with POST, and change nothing. */
const ADMIN_LOOKUPS = /\/(database\/query|database-backup|account-mail\/preview)$/;

function announceAdminRequest(path: string, init: RequestInit, answer: Promise<Response>): void {
  if (typeof window === 'undefined' || !ADMIN.test(path)) return;
  const changes = !isRead(init) && !ADMIN_LOOKUPS.test(path);
  const detail: AdminRequest = { answer, changes };
  window.dispatchEvent(new CustomEvent(ADMIN_REQUEST_EVENT, { detail }));
}

/** The machine-readable reason the API gives for a refusal; the answer can still be read. */
function refusalType(resp: Response): Promise<unknown> {
  return resp
    .clone()
    .json()
    .then((body) => body?.detail?.error?.type)
    .catch(() => undefined);
}

/**
 * The session is an HttpOnly cookie, so `credentials: 'include'` is not optional: without it a
 * cross-origin deployment sends an anonymous request. `X-Agent-Account` carries no authority.
 *
 * A 401 is reported once, as an event, and returned; there is no refresh token to retry with. A
 * read answered 429 is sent again after a wait, up to `RATE_LIMIT_RETRIES` times.
 */
export function fetchWithAuth(path: string, init: RequestInit = {}): Promise<Response> {
  const answer = send(path, init);
  announceAdminRequest(path, init, answer);
  if (isPlainRead(init)) noteOpeningRead(path, answer, init.signal);
  return answer;
}

async function send(path: string, init: RequestInit): Promise<Response> {
  let headers = init.headers;
  if (pinnedAccount) {
    const pinned = new Headers(init.headers);
    if (!pinned.has('X-Agent-Account')) pinned.set('X-Agent-Account', pinnedAccount);
    headers = pinned;
  }
  const request: RequestInit = {
    // Every read asks the server. Under the default, a page opened with Back takes a stored answer
    // as it is, even one marked `no-cache` or one an earlier account was sent.
    cache: isRead(init) ? 'no-cache' : undefined,
    ...init,
    ...(headers === undefined ? {} : { headers }),
    credentials: 'include',
  };
  const waitsOutLimit = isPlainRead(init);
  let resp: Response;
  for (let refusals = 0; ; refusals += 1) {
    if (waitsOutLimit) {
      const held = limitedUntil - Date.now();
      if (held > 0) {
        await pause(held + Math.random() * RATE_LIMIT_SPREAD_MS, init.signal);
        init.signal?.throwIfAborted();
      }
    }
    resp = await safeFetch(`${agentApiBase}${path}`, request);
    if (resp.status !== 429 || !waitsOutLimit || refusals >= RATE_LIMIT_RETRIES) break;
    if ((await refusalType(resp)) === 'too_many_downloads') break;
    const ceiling = Math.min(RATE_LIMIT_MIN_MS * 2 ** refusals, RATE_LIMIT_MAX_MS);
    const asked = Math.min(retryAfterMs(resp), RATE_LIMIT_RETRY_AFTER_MAX_MS);
    limitedUntil = Math.max(limitedUntil, Date.now() + reconnectDelay(ceiling, asked));
    void resp.body?.cancel().catch(() => undefined);
  }

  if (isAnswer(resp)) readAnswered();
  if (resp.status === 401) notifyAuthExpired();
  if (resp.status === 409 && typeof window !== 'undefined') {
    const type = await refusalType(resp);
    if (type === 'account_switched') window.dispatchEvent(new Event(ACCOUNT_SWITCHED_EVENT));
  }

  return resp;
}

const REQUEST_PARTS = new Set(['body', 'query', 'path', 'header', 'cookie']);

const VALIDATION_FIELDS_SHOWN = 3;

function validationField(loc: unknown): string {
  if (!Array.isArray(loc)) return '';
  const named = typeof loc[0] === 'string' && REQUEST_PARTS.has(loc[0]) ? loc.slice(1) : loc;
  return named
    .map((part) => (typeof part === 'number' ? String(part + 1) : String(part).replace(/_/g, ' ')))
    .join(' ');
}

/**
 * One sentence per field FastAPI rejected, never repeating the input, which can be a key or a whole
 * prompt. Null for a list that is not that shape.
 */
function validationMessage(detail: unknown[]): string | null {
  const messages: string[] = [];
  for (const entry of detail) {
    if (!entry || typeof entry !== 'object') continue;
    const { loc, msg } = entry as { loc?: unknown; msg?: unknown };
    if (typeof msg !== 'string' || !msg.trim()) continue;
    // Pydantic puts this before a validator's own sentence.
    const text = msg.trim().replace(/^(Value error|Assertion failed), /, '');
    const field = validationField(loc);
    const message = field ? `${field}: ${text}` : text;
    if (!messages.includes(message)) messages.push(message);
  }
  if (messages.length === 0) return null;
  const shown = messages.slice(0, VALIDATION_FIELDS_SHOWN).join('; ');
  const more = messages.length - VALIDATION_FIELDS_SHOWN;
  return more > 0 ? `${shown} (and ${more} more)` : shown;
}

function detailMessage(detail: unknown): string {
  if (typeof detail === 'string') return detail;
  return (Array.isArray(detail) ? validationMessage(detail) : null) ?? JSON.stringify(detail);
}

function statusLine(resp: Response): string {
  return resp.statusText ? `HTTP ${resp.status}: ${resp.statusText}` : `HTTP ${resp.status}`;
}

async function readContent<T>(resp: Response): Promise<T> {
  try {
    return (await resp.json()) as T;
  } catch (cause) {
    noteBrokenAnswer(resp, cause);
    throw cause;
  }
}

export async function jsonOrThrow<T>(resp: Response): Promise<T> {
  if (resp.ok) return readContent<T>(resp);

  let errorData: unknown = null;
  try {
    errorData = await resp.json();
  } catch {
    // Typically an edge proxy's HTML error page: classified by its status.
    throw new APIError(httpStatusToErrorCode(resp.status), statusLine(resp), resp.status);
  }

  let errorCode = 'UNKNOWN_ERROR';
  let errorMessage = '';

  if (errorData && typeof errorData === 'object') {
    const data = errorData as Record<string, unknown>;
    const detail =
      data.detail && typeof data.detail === 'object' && !Array.isArray(data.detail)
        ? (data.detail as Record<string, unknown>)
        : undefined;
    const structuredError =
      data.error && typeof data.error === 'object'
        ? (data.error as Record<string, unknown>)
        : detail?.error && typeof detail.error === 'object'
          ? (detail.error as Record<string, unknown>)
          : undefined;

    if (structuredError) {
      // `type` is the machine-readable reason that callers recover on; the message is prose, shown
      // and never parsed.
      const error = structuredError;
      errorMessage = (error.message as string) || errorMessage;
      if (typeof error.type === 'string' && error.type) errorCode = error.type;
    } else if (typeof detail?.code === 'string' && typeof detail.message === 'string') {
      // A provider credential error must not be mistaken for an expired session.
      errorCode = detail.code;
      errorMessage = detail.message;
    } else if (data.detail) {
      errorMessage = detailMessage(data.detail);
    }
  }

  throw new APIError(errorCode, errorMessage, resp.status);
}
