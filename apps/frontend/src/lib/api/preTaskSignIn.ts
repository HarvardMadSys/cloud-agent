import { APIError, worded } from '@/lib/utils/errors';
import '@/lib/i18n/dictionaries/guidedSignIn';
import { fetchWithAuth, jsonOrThrow } from './client';
import { pause, reconnectDelay } from './reconnect';
import { jsonRequest, requestJson, requestOk } from './request';
import { splitFrames, type SseFrame } from './sse';
import { watchConnection, type WatchedConnection } from './streamWatchdog';

// Apart from `subscriptionLogins`, which the new-task page needs at once: only the dialog signs in.

export interface PreTaskSignInSession {
  id: string;
  runtime: string;
  state: string;
  rows: number;
  cols: number;
  last_seq: number;
}

const PATH = '/v1/agent/subscription-logins';

/** Boot one disposable pre-task CLI sign-in container for a kept-login agent. */
export async function startPreTaskSignIn(
  runtime: string,
  size: { rows: number; cols: number } = { rows: 24, cols: 80 },
): Promise<PreTaskSignInSession> {
  return requestJson<PreTaskSignInSession>(
    `${PATH}/${encodeURIComponent(runtime)}/sign-in`,
    jsonRequest('POST', size),
  );
}

/** Encode UTF-8 text into base64 for PTY stdin transport. */
function encodeUtf8Base64(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let binary = '';
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary);
}

/** The bytes of one base64 PTY stdout chunk. */
function decodeBase64(encoded: string): Uint8Array {
  const binary = atob(encoded);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return bytes;
}

/** A page whose sign-in gave way to another, or is about to, reads why, in its own language. */
const REFUSALS = {
  sign_in_replaced: 'subscription.guidedReplaced',
  sign_in_being_replaced: 'subscription.guidedBeingReplaced',
} as const;

/** Send UTF-8 input to a running disposable pre-task sign-in PTY. */
export async function sendPreTaskSignInInput(
  runtime: string,
  sessionId: string,
  text: string,
): Promise<void> {
  await requestOk(
    `${PATH}/${encodeURIComponent(runtime)}/sign-in/${encodeURIComponent(sessionId)}/input`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ data: encodeUtf8Base64(text) }),
    },
  ).catch(worded(REFUSALS));
}

/**
 * How often a finished sign-in is sent for storing before its owner is told that it failed: over at
 * least 15 seconds, longer than the server tries to end one that gives way to another.
 */
const COMPLETE_ATTEMPTS = 6;

/**
 * Harvest the completed disposable sign-in file and store it encrypted for future chats.
 *
 * Its owner is done at the vendor, so a request that got no answer is sent again: the sandbox
 * keeps the sign-in until it is stored.
 */
export async function completePreTaskSignIn(
  runtime: string,
  sessionId: string,
): Promise<{ kept: boolean }> {
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await requestJson<{ kept: boolean }>(
        `${PATH}/${encodeURIComponent(runtime)}/sign-in/${encodeURIComponent(sessionId)}/complete`,
        { method: 'POST' },
      ).catch(worded(REFUSALS));
    } catch (cause) {
      if (attempt >= COMPLETE_ATTEMPTS || (cause instanceof APIError && !mayPass(cause))) {
        throw cause;
      }
      await pause(reconnectDelay(500 * 2 ** attempt));
    }
  }
}

/** Cancel and remove a disposable pre-task sign-in container, also from a page being closed. */
export async function cancelPreTaskSignIn(runtime: string, sessionId: string): Promise<void> {
  await requestOk(
    `${PATH}/${encodeURIComponent(runtime)}/sign-in/${encodeURIComponent(sessionId)}`,
    { method: 'DELETE', keepalive: true },
  );
}

interface SignInHandlers {
  signal?: AbortSignal;
  onOutput: (text: string) => void;
  onExit: (exitCode: number) => void;
}

/** Refusals that may pass; any other, such as that of a session that is gone, is final. */
function mayPass({ statusCode = 500 }: APIError): boolean {
  return statusCode === 429 || statusCode >= 500;
}

/**
 * Stream live output and exit status from one disposable pre-task CLI sign-in session.
 *
 * The server ends every stream within 15 minutes, and a phone drops it while its owner signs in
 * elsewhere, so it goes on from the last event read until the CLI exits or the session is gone.
 */
export async function streamPreTaskSignIn(
  runtime: string,
  sessionId: string,
  handlers: SignInHandlers,
): Promise<void> {
  const { signal, onOutput, onExit } = handlers;
  const path = `${PATH}/${encodeURIComponent(runtime)}/sign-in/${encodeURIComponent(sessionId)}/stream`;
  let cursor = 0;
  let exited = false;
  let failures = 0;
  // A character may be split between two events. A new connection goes on from the event after the
  // last one read, so the decoder outlives each of them.
  const outputDecoder = new TextDecoder();

  const dispatch = ({ event, data }: SseFrame): void => {
    let payload: { seq?: number; data?: string; exit_code?: number } | null;
    try {
      payload = JSON.parse(data) as typeof payload;
    } catch {
      return;
    }
    // `attached` names where history ends, which is not yet read.
    if (event === 'attached' || typeof payload?.seq !== 'number' || payload.seq <= cursor) return;
    cursor = payload.seq;
    failures = 0;
    if (event === 'output' && typeof payload.data === 'string') {
      onOutput(outputDecoder.decode(decodeBase64(payload.data), { stream: true }));
    } else if (event === 'reset') {
      // Output was dropped here: what follows is not the rest of a character begun before it.
      outputDecoder.decode();
    } else if (event === 'exit') {
      exited = true;
      onExit(typeof payload.exit_code === 'number' ? payload.exit_code : 1);
    }
  };

  const readOnce = async (connection: WatchedConnection): Promise<void> => {
    const response = await fetchWithAuth(`${path}?after=${cursor}`, {
      headers: { Accept: 'text/event-stream' },
      signal: connection.signal,
    });
    if (!response.ok) await jsonOrThrow<never>(response).catch(worded(REFUSALS));
    const reader = response.body?.getReader();
    if (!reader) return;
    const decoder = new TextDecoder();
    let buffered = '';
    try {
      while (!exited) {
        const { value, done } = await connection.read(reader);
        if (done) return;
        const split = splitFrames(buffered + decoder.decode(value, { stream: true }));
        buffered = split.rest;
        split.frames.forEach(dispatch);
      }
    } finally {
      await reader.cancel().catch(() => {});
    }
  };

  while (!exited && !signal?.aborted) {
    const connection = watchConnection(signal);
    try {
      await readOnce(connection);
    } catch (cause) {
      if (signal?.aborted) return;
      if (cause instanceof APIError && !mayPass(cause)) throw cause;
    } finally {
      connection.close();
    }
    if (!exited) await pause(reconnectDelay(Math.min(100 * 2 ** failures++, 5_000)), signal);
  }
}
