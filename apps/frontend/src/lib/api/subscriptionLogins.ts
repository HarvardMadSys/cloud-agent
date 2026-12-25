import { fetchWithAuth, jsonOrThrow } from './client';
import type { ApiSchemas } from './generated';
import { jsonRequest, requestJson, requestOk } from './request';
import { splitFrames } from './sse';
import { notifyKeptSignInsChanged } from '@/components/features/agents/composer/subscriptionSignInEvents';

/** Never the sign-in itself, which no route answers. */
export type KeptSignIn = ApiSchemas['KeptSignIn'];

export type SubscriptionQuotaWindow = ApiSchemas['SubscriptionQuotaWindow'];
export type SubscriptionQuotaStatus = SubscriptionQuotaWindow['status'];
export type SubscriptionSnapshot = ApiSchemas['SubscriptionSnapshotResponse'];

export interface SubscriptionState {
  kept: KeptSignIn[];
  snapshots: SubscriptionSnapshot[];
}

export interface PreTaskSignInSession {
  id: string;
  runtime: string;
  state: string;
  rows: number;
  cols: number;
  last_seq: number;
}

const PATH = '/v1/agent/subscription-logins';

export async function getSubscriptionState(signal?: AbortSignal): Promise<SubscriptionState> {
  const response = await requestJson<ApiSchemas['KeptSignInList']>(PATH, { signal });
  return {
    kept: response.kept ?? [],
    snapshots: response.snapshots ?? [],
  };
}

export async function listKeptSignIns(signal?: AbortSignal): Promise<KeptSignIn[]> {
  return (await getSubscriptionState(signal)).kept;
}

/** Each chat that still holds it drops it when its agent next starts. */
export async function forgetKeptSignIn(runtime: string): Promise<void> {
  await requestOk(`${PATH}/${encodeURIComponent(runtime)}`, { method: 'DELETE' });
  notifyKeptSignInsChanged();
}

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

/** Decode base64 PTY stdout chunk into UTF-8 text. */
function decodeUtf8Base64(encoded: string): string {
  const binary = atob(encoded);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return new TextDecoder('utf-8', { fatal: false }).decode(bytes);
}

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
  );
}

/** Harvest the completed disposable sign-in file and store it encrypted for future chats. */
export async function completePreTaskSignIn(
  runtime: string,
  sessionId: string,
): Promise<{ kept: boolean }> {
  return requestJson<{ kept: boolean }>(
    `${PATH}/${encodeURIComponent(runtime)}/sign-in/${encodeURIComponent(sessionId)}/complete`,
    { method: 'POST' },
  );
}

/** Cancel and remove a disposable pre-task sign-in container. */
export async function cancelPreTaskSignIn(runtime: string, sessionId: string): Promise<void> {
  await requestOk(
    `${PATH}/${encodeURIComponent(runtime)}/sign-in/${encodeURIComponent(sessionId)}`,
    { method: 'DELETE' },
  );
}

/** Stream live output and exit status from one disposable pre-task CLI sign-in session. */
export async function streamPreTaskSignIn(
  runtime: string,
  sessionId: string,
  handlers: {
    signal?: AbortSignal;
    onOutput: (text: string) => void;
    onExit: (exitCode: number) => void;
  },
): Promise<void> {
  const response = await fetchWithAuth(
    `${PATH}/${encodeURIComponent(runtime)}/sign-in/${encodeURIComponent(sessionId)}/stream?after=0`,
    {
      headers: { Accept: 'text/event-stream' },
      signal: handlers.signal,
    },
  );
  if (!response.ok) {
    await jsonOrThrow<never>(response);
  }
  const reader = response.body?.getReader();
  if (!reader) return;
  const decoder = new TextDecoder();
  let buffered = '';
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      const split = splitFrames(buffered + decoder.decode(value, { stream: true }));
      buffered = split.rest;
      for (const frame of split.frames) {
        if (!frame.data) continue;
        let payload: { data?: string; exit_code?: number } | null = null;
        try {
          payload = JSON.parse(frame.data) as { data?: string; exit_code?: number };
        } catch {
          continue;
        }
        if (frame.event === 'output' && typeof payload?.data === 'string') {
          handlers.onOutput(decodeUtf8Base64(payload.data));
        } else if (frame.event === 'exit') {
          handlers.onExit(typeof payload?.exit_code === 'number' ? payload.exit_code : 1);
          return;
        }
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}
