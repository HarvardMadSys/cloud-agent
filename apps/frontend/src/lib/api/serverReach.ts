// Whether the control plane answers this tab's reads. A read that gets no answer keeps what it
// shows and reports it here (`readFailed`); one clock then asks `/healthz` while the page is
// visible. The first answer to any request ends the outage, and every waiting read is asked to read
// again once (`onRetryReads`).

import { useEffect, useSyncExternalStore } from 'react';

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

function tellReconnecting(): void {
  for (const listener of [...reconnectingListeners]) listener();
}

function setReconnecting(value: boolean): void {
  if (reconnecting === value) return;
  reconnecting = value;
  tellReconnecting();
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

function startOutage(): void {
  if (since !== null) return;
  since = Date.now();
  quiet = setTimeout(() => setReconnecting(true), QUIET_MS);
  startClock();
}

if (typeof window !== 'undefined') {
  // What is lost may have changed: the network, or only the server (`connectionLost`).
  window.addEventListener('offline', tellReconnecting);
  window.addEventListener('online', () => {
    if (since === null) return;
    tellReconnecting();
    // Asks soon, however long the network was away.
    clock?.();
    startClock();
  });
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
  startOutage();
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

/**
 * How often a request is sent again after an outage before its failure counts. The server answered
 * in between, so something other than the connection is in its way.
 */
const RESENDS = 5;

/** Why a request that waited for the server was given up: the reader took it back. */
export class TakenBack extends Error {}

/** Resolves once an outage is over, and rejects with `TakenBack` if `takenBack` aborts first. */
function outageOver(takenBack: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    // Taken back while a try was out.
    if (takenBack.aborted) {
      reject(new TakenBack());
      return;
    }
    const giveUp = () => {
      stop();
      reject(new TakenBack());
    };
    const stop = onRetryReads(() => {
      stop();
      takenBack.removeEventListener('abort', giveUp);
      resolve();
    });
    takenBack.addEventListener('abort', giveUp, { once: true });
  });
}

/**
 * Runs `send`, and while it does not reach the server, again each time the server is back. A
 * request that timed out may still be running there, so it is not repeated.
 */
export async function sendOnceReached<T>(
  send: () => Promise<T>,
  { onWaiting, takenBack }: { onWaiting: (waits: boolean) => void; takenBack: AbortSignal },
): Promise<T> {
  for (let resends = 0; ; resends += 1) {
    try {
      return await send();
    } catch (cause) {
      const timedOut = (cause as { code?: unknown } | null)?.code === 'TIMEOUT_ERROR';
      if (timedOut || resends === RESENDS || !readFailed(cause)) throw cause;
    }
    onWaiting(true);
    await outageOver(takenBack);
    onWaiting(false);
  }
}

export function useReconnecting(): boolean {
  return useSyncExternalStore(onReconnectingChanged, isReconnecting, () => false);
}

function connectionLost(): 'offline' | 'reconnecting' | null {
  if (!reconnecting) return null;
  return navigator.onLine ? 'reconnecting' : 'offline';
}

/**
 * Takes the browser's word that it has no network, for a page at rest, which reads nothing and
 * would not notice. The clock asks, so a browser that is wrong ends this before anything is said.
 */
export function useNetworkWatch(): void {
  useEffect(() => {
    if (!navigator.onLine) startOutage();
    window.addEventListener('offline', startOutage);
    return () => window.removeEventListener('offline', startOutage);
  }, []);
}

/** What is lost while the server does not answer: this device's network, or only the server. */
export function useConnectionLost() {
  return useSyncExternalStore(onReconnectingChanged, connectionLost, () => null);
}

/** Forget any outage; tests share this module, and call it before each. */
export function resetServerReach(ask: Probe = askControlPlane): void {
  endOutage();
  probe = ask;
}
