// Whether the control plane answers this tab's reads. A read that gets no answer keeps what it
// shows and reports it here (`readFailed`); one clock then asks `/healthz` while the page is
// visible. The first answer to any request ends the outage, and every waiting read is asked to read
// again once (`onRetryReads`).

import { useSyncExternalStore } from 'react';

import { agentApiBase } from '@/config/env';
import { httpStatusToErrorCode } from '@/lib/utils/errors';
import { pollWhileVisible } from '@/lib/visiblePolling';

import { reconnectDelay } from './reconnect';

/** How long reads go unanswered before the shell says that it is reconnecting. */
export const QUIET_MS = 5_000;
export const RETRY_MIN_MS = 1_000;
export const RETRY_MAX_MS = 15_000;

/**
 * What `errors.ts` calls a request with no response, and the edge's own page for a gateway that is
 * down.
 */
const UNANSWERED = new Set(['NETWORK_ERROR', 'SERVICE_UNAVAILABLE', 'TIMEOUT_ERROR']);

/** Null while reads are answered. */
let since: number | null = null;
let reconnecting = false;
let quiet: ReturnType<typeof setTimeout> | undefined;
let clock: (() => void) | null = null;
const reconnectingListeners = new Set<() => void>();
const retryListeners = new Set<() => void>();

type Probe = (signal: AbortSignal) => Promise<boolean>;

/** Answers without a session and reads nothing. */
async function askControlPlane(signal: AbortSignal): Promise<boolean> {
  try {
    const response = await fetch(`${agentApiBase}/healthz`, {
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
 * Whether the control plane sent `response`, whatever its status: the edge's own page for a gateway
 * that is down is not JSON.
 */
export function isAnswer(response: Response): boolean {
  if (response.ok || !UNANSWERED.has(httpStatusToErrorCode(response.status))) return true;
  return /\bjson\b/i.test(response.headers.get('content-type') ?? '');
}

export function isUnanswered(cause: unknown): boolean {
  return cause instanceof Error && UNANSWERED.has(String((cause as { code?: unknown }).code));
}

/**
 * Returns whether the control plane did not answer: the caller then keeps what it shows and reads
 * again when `onRetryReads` asks.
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

export function readAnswered(): void {
  if (since === null) return;
  endOutage();
  retryReads();
}

/** Called once, when an outage ends. */
export function onRetryReads(listener: () => void): () => void {
  retryListeners.add(listener);
  return () => retryListeners.delete(listener);
}

export function isReconnecting(): boolean {
  return reconnecting;
}

/** Whether a read got no answer and none has since: `isReconnecting` follows after `QUIET_MS`. */
export function readsUnanswered(): boolean {
  return since !== null;
}

export function onReconnectingChanged(listener: () => void): () => void {
  reconnectingListeners.add(listener);
  return () => reconnectingListeners.delete(listener);
}

export function useReconnecting(): boolean {
  return useSyncExternalStore(onReconnectingChanged, isReconnecting, () => false);
}

/** Forget any outage; tests share this module, and call it before each. */
export function resetServerReach(ask: Probe = askControlPlane): void {
  endOutage();
  probe = ask;
}
