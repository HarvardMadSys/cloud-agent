import { httpStatusToErrorCode } from '@/lib/utils/errors';

import { jsonOrThrow } from '../client';
import { pause, reconnectDelay } from '../reconnect';
import { isAnswer } from '../serverReach';

/** The ceilings of the waits before an unanswered request is sent again. */
const RESEND_MS = [1_000, 2_000];

async function responseErrorType(resp: Response): Promise<string | null> {
  try {
    const body = (await resp.clone().json()) as {
      error?: { type?: unknown };
      detail?: { error?: { type?: unknown } };
    };
    const type = body.error?.type ?? body.detail?.error?.type;
    return typeof type === 'string' ? type : null;
  } catch {
    return null;
  }
}

/**
 * The control plane answers a resent request with what the first one made, so an unanswered
 * action's id must outlive a lost response: session storage keeps it, under the action's `key`,
 * across a reload.
 */
const pendingIds = new Map<string, string>();

function pendingId(key: string): string {
  let id = pendingIds.get(key);
  try {
    id ??= globalThis.sessionStorage?.getItem(key) ?? undefined;
  } catch {
    // Storage may be blocked; the id in memory still covers repeated clicks.
  }
  id ??=
    globalThis.crypto?.randomUUID?.() ??
    `submit-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
  pendingIds.set(key, id);
  try {
    globalThis.sessionStorage?.setItem(key, id);
  } catch {
    // As above.
  }
  return id;
}

/** Leaves an id that a later submission has rotated. */
function clearPendingId(key: string, id: string): void {
  if (pendingIds.get(key) !== id) return;
  pendingIds.delete(key);
  try {
    if (globalThis.sessionStorage?.getItem(key) === id) {
      globalThis.sessionStorage.removeItem(key);
    }
  } catch {
    // Best effort.
  }
}

/**
 * Send again while the edge's own page says that the control plane is out of reach. The shared id
 * makes that safe. An answer of the control plane is never repeated, nor is a timeout, whose
 * request may still be running.
 */
async function sendUntilReached(send: () => Promise<Response>): Promise<Response> {
  let resp = await send();
  for (const ceiling of RESEND_MS) {
    if (isAnswer(resp) || httpStatusToErrorCode(resp.status) !== 'SERVICE_UNAVAILABLE') break;
    void resp.body?.cancel().catch(() => undefined);
    await pause(reconnectDelay(ceiling));
    resp = await send();
  }
  return resp;
}

/**
 * Send one user action under one id, however many times it is retried. `idempotency_conflict` means
 * that the id was used for different content, so it rotates and, unless that was the same action
 * (`earlier`), the request is sent once more. A refusal of type `retires` ends the submission; any
 * other failure keeps the id, since a lost response may hide a committed one.
 */
export async function submitOnce<T>(
  key: string,
  send: (requestId: string) => Promise<Response>,
  {
    read = jsonOrThrow<T>,
    retires = '',
    earlier,
  }: {
    read?: typeof jsonOrThrow<T>;
    retires?: string;
    /**
     * What the id was used for, if it was this action: gives its answer, or throws to say what
     * differs. While that cannot be read, the id is kept.
     */
    earlier?: (conflict: Response) => Promise<(() => T) | null>;
  } = {},
): Promise<T> {
  let id = pendingId(key);
  let resp = await sendUntilReached(() => send(id));
  let refusal = resp.ok ? null : await responseErrorType(resp);
  if (resp.status === 409 && refusal === 'idempotency_conflict') {
    const made = await earlier?.(resp);
    clearPendingId(key, id);
    if (made) return made();
    id = pendingId(key);
    resp = await sendUntilReached(() => send(id));
    refusal = resp.ok ? null : await responseErrorType(resp);
  }
  if (refusal !== null && refusal === retires) clearPendingId(key, id);
  const result = await read(resp);
  clearPendingId(key, id);
  return result;
}
