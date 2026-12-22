// Centralized HTTP client.
//
// Sign-in ends in an HttpOnly session cookie, which JavaScript cannot read and
// therefore cannot leak. Every request simply carries `credentials: 'include'`
// and the browser attaches the cookie. A 401 here means the session is over,
// and the caller is sent back to sign in.
//
// In `jsonOrThrow` below, a plain `detail` is shown as sent with UNKNOWN_ERROR:
// no code is inferred from the wording. The structured
// `{ error: { type, message } }` branch is this service's own shape, and it
// classifies by `type` alone.

import { APIError, httpStatusToErrorCode } from '@/lib/utils/errors';

import { reconnectDelay, retryAfterMs } from './reconnect';
import { isAnswer, readAnswered } from './serverReach';

/**
 * Dispatched when the control plane says the session is gone. `AuthProvider`
 * listens and drops the user, which sends the app back through sign-in.
 */
export const AUTH_EXPIRED_EVENT = 'cloud-agent:auth-expired';
/** Fired when the API refuses a request pinned to an account the browser left. */
export const ACCOUNT_SWITCHED_EVENT = 'cloud-agent:account-switched';

// The local account this tab shows. Every request names it, and the API
// refuses (409 account_switched) once the browser's active account is another,
// so a tab left on one account never acts as the next one.
let pinnedAccount: string | null = null;

/** Name the local account this tab shows on every request, or stop naming one. */
export function pinAccount(accountId: string | null): void {
  pinnedAccount = accountId;
}

// Wrap fetch so a genuine connectivity failure (DNS, offline, connection
// refused/reset) — which rejects with a TypeError before any response exists —
// surfaces as a NETWORK_ERROR APIError instead of a raw, unmapped TypeError.
// This is the ONLY path that should produce NETWORK_ERROR; once a response is
// received the connection is fine and errors are classified by status instead.
export async function safeFetch(input: string, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(input, init);
  } catch (err) {
    if (err instanceof APIError) throw err;
    // An intentional abort (AbortController on unmount, debounced search, etc.)
    // isn't a connectivity failure — let it propagate so callers can ignore it
    // rather than surface "check your connection".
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

// A 429 on a read is waited out here, not shown. Opening a task sends about
// ten reads, so opening several quickly can pass a per-client request limit at
// a proxy in front of the control plane. That limit clears within seconds, and
// a read can be sent again safely, so the page keeps loading meanwhile instead
// of saying "Too many requests" and leaving the reader to press Retry.
//
// The wait is shared by every read in the tab: once one is refused, the others
// hold until the same moment (`limitedUntil`) and then leave spread over
// `RATE_LIMIT_SPREAD_MS`, since sending them at once would only pass the limit
// again. Writes are never repeated: a refused write may be one the service
// counts on purpose (`queued_turn_limit`), and the reader should see it. The
// streams keep their own schedule (`reconnect.ts`).

/** How many times one read is sent again after a 429. */
export const RATE_LIMIT_RETRIES = 4;
/** The ceiling of the first wait; it doubles with each refusal of the same read. */
export const RATE_LIMIT_MIN_MS = 1_000;
/** The largest that ceiling grows to. */
export const RATE_LIMIT_MAX_MS = 8_000;
/** The longest `Retry-After` a read waits for before it is sent again. */
export const RATE_LIMIT_RETRY_AFTER_MAX_MS = 10_000;
/** Reads held by the same refusal leave spread over this long. */
export const RATE_LIMIT_SPREAD_MS = 500;

/** Until when this tab's reads hold, after a 429 (epoch milliseconds). */
let limitedUntil = 0;

/** Forget the current hold. For tests. */
export function resetRateLimitHold(): void {
  limitedUntil = 0;
}

/** A GET or HEAD that is not a stream: safe to send again, and not long-lived. */
function isPlainRead(init: RequestInit): boolean {
  const method = (init.method ?? 'GET').toUpperCase();
  if (method !== 'GET' && method !== 'HEAD') return false;
  return !/text\/event-stream/i.test(new Headers(init.headers).get('Accept') ?? '');
}

/** Wait `ms`, or reject as `fetch` does when `signal` aborts first. */
function pause(ms: number, signal?: AbortSignal | null): Promise<void> {
  return new Promise((resolve, reject) => {
    const aborted = () =>
      reject(signal?.reason ?? new DOMException('The operation was aborted.', 'AbortError'));
    if (signal?.aborted) {
      aborted();
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      aborted();
    };
    signal?.addEventListener('abort', onAbort, { once: true });
  });
}

/**
 * Issue an authenticated request.
 *
 * The name is kept from the source so the moved API client reads the same, but
 * the mechanism is the session cookie, and `credentials: 'include'` is not
 * optional — omitting it on a cross-origin deployment silently produces an
 * anonymous request that 401s. The only header added is `X-Agent-Account`, the
 * local account this tab shows (see `pinAccount`); it carries no authority.
 *
 * A 401 is reported to the app once, as an event, and then returned. It is not
 * retried: there is no refresh token here, so a second attempt would fail the
 * same way and only delay the redirect to sign-in.
 *
 * A read answered 429 is sent again after a wait, up to `RATE_LIMIT_RETRIES`
 * times, and only then returned as it is (see `limitedUntil`).
 *
 * Any response the control plane sent, an error included, ends an outage that
 * reads reported (`serverReach.ts`).
 */
export async function fetchWithAuth(
  apiBase: string,
  input: string,
  init: RequestInit = {},
): Promise<Response> {
  let headers = init.headers;
  if (pinnedAccount) {
    const pinned = new Headers(init.headers);
    if (!pinned.has('X-Agent-Account')) pinned.set('X-Agent-Account', pinnedAccount);
    headers = pinned;
  }
  const request: RequestInit = {
    ...init,
    ...(headers === undefined ? {} : { headers }),
    credentials: 'include',
  };
  const waitsOutLimit = isPlainRead(init);
  let resp: Response;
  for (let refusals = 0; ; refusals += 1) {
    if (waitsOutLimit) {
      const held = limitedUntil - Date.now();
      if (held > 0) await pause(held + Math.random() * RATE_LIMIT_SPREAD_MS, init.signal);
    }
    resp = await safeFetch(`${apiBase}${input}`, request);
    if (resp.status !== 429 || !waitsOutLimit || refusals >= RATE_LIMIT_RETRIES) break;
    const ceiling = Math.min(RATE_LIMIT_MIN_MS * 2 ** refusals, RATE_LIMIT_MAX_MS);
    const asked = Math.min(retryAfterMs(resp), RATE_LIMIT_RETRY_AFTER_MAX_MS);
    limitedUntil = Math.max(limitedUntil, Date.now() + reconnectDelay(ceiling, asked));
    void resp.body?.cancel().catch(() => undefined);
  }

  if (isAnswer(resp)) readAnswered();
  if (resp.status === 401) notifyAuthExpired();
  if (resp.status === 409 && typeof window !== 'undefined') {
    const code = await resp
      .clone()
      .json()
      .then((body) => body?.detail?.error?.type)
      .catch(() => undefined);
    if (code === 'account_switched') window.dispatchEvent(new Event(ACCOUNT_SWITCHED_EVENT));
  }

  return resp;
}

/** Where FastAPI found a rejected value: the leading entry of a `loc`. */
const REQUEST_PARTS = new Set(['body', 'query', 'path', 'header', 'cookie']);

/** How many rejected fields one message names before it counts the rest. */
const VALIDATION_FIELDS_SHOWN = 3;

/** `["body", "variables", 0]` as "variables 1"; a rejected body or query as a whole has no name. */
function validationField(loc: unknown): string {
  if (!Array.isArray(loc)) return '';
  const named = typeof loc[0] === 'string' && REQUEST_PARTS.has(loc[0]) ? loc.slice(1) : loc;
  return named
    .map((part) => (typeof part === 'number' ? String(part + 1) : String(part).replace(/_/g, ' ')))
    .join(' ');
}

/**
 * A request FastAPI could not validate is answered with a list, one entry per
 * rejected field: `{ loc, msg, type, input }`. Printed as JSON it reads as a
 * crash and repeats what was typed, a key or a whole prompt included. This
 * says what each entry says, names its field, and never repeats the input.
 *
 * Returns null for a list that is not that shape, which is then shown as sent.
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

/**
 * What a FastAPI `detail` with no typed error in it says: the sentence of an
 * HTTPException as sent, or the fields of a request it could not validate.
 */
function detailMessage(detail: unknown): string {
  if (typeof detail === 'string') return detail;
  return (Array.isArray(detail) ? validationMessage(detail) : null) ?? JSON.stringify(detail);
}

/** `HTTP 502: Bad Gateway`, or `HTTP 502` over HTTP/2, which has no reason phrase. */
function statusLine(resp: Response): string {
  return resp.statusText ? `HTTP ${resp.status}: ${resp.statusText}` : `HTTP ${resp.status}`;
}

export async function jsonOrThrow<T>(resp: Response): Promise<T> {
  if (resp.ok) return resp.json() as Promise<T>;

  let errorData: unknown = null;
  try {
    errorData = await resp.json();
  } catch {
    // Body isn't JSON — typically an edge proxy / load balancer HTML error page,
    // not a connectivity failure (the response arrived). Classify by status so
    // the user sees a timeout / unavailable / server-error message instead of a
    // misleading "check your connection".
    throw new APIError(httpStatusToErrorCode(resp.status), statusLine(resp), resp.status);
  }

  // Handle backend error format: { error: { type: "...", message: "...", code: 500 } },
  // the same object wrapped by FastAPI as { detail: { error: {...} } }, or
  // { detail: "..." } for plain HTTPException/validation errors.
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
      // Backend error format, either direct or under FastAPI's `detail`.
      //
      // Its `type` is the control plane's machine-readable reason, and the one
      // callers recover on: `request_cursor_expired` offers a restart,
      // `revision_conflict` keeps the newer copy, `native_fork_failed` marks a
      // fork failed, and `agent_configuration_error` is an operator's to fix.
      // The message is prose for people, so it is shown and never parsed.
      // Reading it here turned "That page expired" into a signed-out session
      // and every typed 401 into a wrong password.
      const error = structuredError;
      errorMessage = (error.message as string) || errorMessage;
      if (typeof error.type === 'string' && error.type) errorCode = error.type;
    } else if (typeof detail?.code === 'string' && typeof detail.message === 'string') {
      // Typed resource errors retain their own recovery semantics. A provider
      // credential error must not be mistaken for an expired user session.
      errorCode = detail.code;
      errorMessage = detail.message;
    } else if (data.detail) {
      // FastAPI's own formats: { detail: "..." } for an HTTPException, and
      // { detail: [{ loc, msg, ... }] } for a request it could not validate.
      //
      // A string is shown as sent, with no code inferred from the wording.
      // Which sign-in flow a refusal belongs to is carried by the status; a
      // 401 is announced by fetchWithAuth (AUTH_EXPIRED_EVENT), not by string
      // matching.
      errorMessage = detailMessage(data.detail);
    }
  }

  throw new APIError(errorCode, errorMessage, resp.status);
}
