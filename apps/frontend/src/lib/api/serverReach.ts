// Whether the control plane answers this tab's reads.
//
// A deploy or a restart of the control plane leaves the API unanswered for a
// few seconds: the edge answers 502, 503 or 504 with a page of its own, or the
// browser gets no answer at all. A read that gets no answer keeps what it
// shows, shows no error of its own, and reports it here (`readFailed`).
//
// While reads go unanswered, one clock asks the control plane's liveness check
// (`/healthz`) after waits that double from `RETRY_MIN_MS` up to
// `RETRY_MAX_MS`, drawn at random as `reconnect.ts` describes, and only while
// the page is visible. The outage ends at the first answer: the liveness
// check's, or any response the control plane sends to any request, an error
// included (`fetchWithAuth` reports each one with `readAnswered`). Every read
// still waiting is then asked to read again (`onRetryReads`), once. So the
// outage ends even when no read that waits is still on the page. Only when
// nothing has been answered for `QUIET_MS` does the shell say it is
// reconnecting (`useReconnecting`), in one place (`ReconnectingNotice.tsx`),
// and dim what it shows.

import { useSyncExternalStore } from 'react';

import { config } from '@/config/env';
import { httpStatusToErrorCode } from '@/lib/utils/errors';
import { pollWhileVisible } from '@/lib/visiblePolling';

import { reconnectDelay } from './reconnect';

/** How long reads go unanswered before the shell says it is reconnecting. */
export const QUIET_MS = 5_000;
/** The ceiling of the first wait before the liveness check is asked. */
export const RETRY_MIN_MS = 1_000;
/** The largest the ceiling grows to while the outage lasts. */
export const RETRY_MAX_MS = 15_000;

/**
 * The codes the client gives an error that no answer from the control plane
 * stands behind (`errors.ts`): a request that got no response, and the edge's
 * own page for a gateway that is down or timed out.
 */
const UNANSWERED = new Set(['NETWORK_ERROR', 'SERVICE_UNAVAILABLE', 'TIMEOUT_ERROR']);

/** When the current outage began, or null while reads are answered. */
let since: number | null = null;
let reconnecting = false;
let quiet: ReturnType<typeof setTimeout> | undefined;
let clock: (() => void) | null = null;
const reconnectingListeners = new Set<() => void>();
const retryListeners = new Set<() => void>();

/** Whether the control plane answers its liveness check. */
type Probe = (signal: AbortSignal) => Promise<boolean>;

/** Ask `/healthz`, which answers without a session and reads nothing. */
async function askControlPlane(signal: AbortSignal): Promise<boolean> {
  try {
    const response = await fetch(`${config.apiBase}/healthz`, {
      cache: 'no-store',
      credentials: 'include',
      signal,
    });
    return isAnswer(response);
  } catch {
    return false;
  }
}

let probe: Probe = askControlPlane;

function setReconnecting(value: boolean): void {
  if (reconnecting === value) return;
  reconnecting = value;
  for (const listener of [...reconnectingListeners]) listener();
}

function retryReads(): void {
  for (const listener of [...retryListeners]) listener();
}

/** Ask the liveness check after each wait, until something is answered. */
function startClock(): void {
  let ceiling = RETRY_MIN_MS;
  const next = () => {
    const wait = reconnectDelay(ceiling);
    ceiling = Math.min(ceiling * 2, RETRY_MAX_MS);
    return wait;
  };
  clock = pollWhileVisible(async (signal) => {
    if (await probe(signal)) readAnswered();
    return next();
  }, next());
}

function endOutage(): void {
  since = null;
  clearTimeout(quiet);
  clock?.();
  clock = null;
  setReconnecting(false);
}

/**
 * Whether the control plane sent `response`, whatever its status: everything
 * but the edge's own page for a gateway that is down or timed out, which is
 * not JSON (`jsonOrThrow` gives it the same codes as `UNANSWERED`).
 */
export function isAnswer(response: Response): boolean {
  if (response.ok || !UNANSWERED.has(httpStatusToErrorCode(response.status))) return true;
  return /\bjson\b/i.test(response.headers.get('content-type') ?? '');
}

/** Whether `cause` is a read that the control plane did not answer. */
export function isUnanswered(cause: unknown): boolean {
  return cause instanceof Error && UNANSWERED.has(String((cause as { code?: unknown }).code));
}

/**
 * Report a failed read. Returns whether the control plane did not answer it:
 * the caller then keeps what it shows and shows no error, and reads again when
 * `onRetryReads` asks.
 */
export function readFailed(cause: unknown): boolean {
  if (!isUnanswered(cause)) return false;
  if (since === null) {
    since = Date.now();
    quiet = setTimeout(() => setReconnecting(true), QUIET_MS);
    startClock();
  }
  return true;
}

/** Report a response the control plane sent. It ends an outage. */
export function readAnswered(): void {
  if (since === null) return;
  endOutage();
  retryReads();
}

/**
 * Call `listener` when the reads that went unanswered should try again: once,
 * when an outage ends.
 */
export function onRetryReads(listener: () => void): () => void {
  retryListeners.add(listener);
  return () => retryListeners.delete(listener);
}

export function isReconnecting(): boolean {
  return reconnecting;
}

export function onReconnectingChanged(listener: () => void): () => void {
  reconnectingListeners.add(listener);
  return () => reconnectingListeners.delete(listener);
}

/** Whether reads have gone unanswered for `QUIET_MS` and still are. */
export function useReconnecting(): boolean {
  return useSyncExternalStore(onReconnectingChanged, isReconnecting, () => false);
}

/**
 * Forget any outage, and ask `ask` in place of the liveness check from now on.
 * Tests share this module between them, and call it before each.
 */
export function resetServerReach(ask: Probe = askControlPlane): void {
  endOutage();
  probe = ask;
}
