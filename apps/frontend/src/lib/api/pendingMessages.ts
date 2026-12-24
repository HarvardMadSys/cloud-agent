// Sending is one request whatever the conversation is doing: idle, the answer carries `job`; busy,
// the message waits and it carries `pending`. A change to a waiting message names the revision it
// was read at; a stale one is refused with `409 revision_conflict` and the message as it is now
// (`current`). Nothing here retries a conflict.

import { fetchWithAuth } from './client';
import { jsonOrThrowKeeping, jsonRequest } from './request';
import type { AgentJobApi } from './agents';
import { submitOnce } from './agents/idempotency';
import type { ApiSchemas } from './generated';
import { APIError, worded } from '@/lib/utils/errors';

/**
 * `position` is the send order, assigned once; an edit never moves it. A `held` message is being
 * edited, or was refused by a check (`last_error`); nothing goes past it.
 */
export type PendingMessageApi = ApiSchemas['AgentPendingMessageResponse'];

/** Only the owner's continue clears it. */
export type QueuePausedReason = NonNullable<PendingQueue['queue_paused_reason']>;

/**
 * `job` stays the client's own job type. `not_delivered_reason`, send-now only: why the live turn
 * cannot have it. It still waits, and goes when the turn ends.
 */
export type ThreadMessageResultApi = Omit<
  ApiSchemas['AgentThreadMessageResult'],
  'job' | 'pending'
> & {
  pending: PendingMessageApi | null;
  /** The turn this request started: the message just sent, or one that waited before it. */
  job: AgentJobApi | null;
};

export type ThreadMessageRequest = ApiSchemas['AgentThreadMessageCreate'];

type PendingMessageEdit = Omit<ApiSchemas['AgentPendingMessageUpdate'], 'revision'>;

type PendingQueue = ApiSchemas['AgentThreadQueueResponse'];

function threadPath(threadId: string): string {
  return `/v1/agent/threads/${encodeURIComponent(threadId)}`;
}

function messagePath(threadId: string, messageId: string): string {
  return `${threadPath(threadId)}/messages/${encodeURIComponent(messageId)}`;
}

const REFUSALS = { session_reset_refused: 'queue.sessionReset' } as const;

/** The message as it is now, from a `409 revision_conflict`. */
export function conflictCurrent(cause: unknown): PendingMessageApi | null {
  if (!(cause instanceof APIError)) return null;
  const current = cause.details?.current;
  return current && typeof current === 'object' ? (current as PendingMessageApi) : null;
}

function queueJson<T>(resp: Response): Promise<T> {
  return jsonOrThrowKeeping<T, { detail?: { error?: { current?: unknown } } }>(resp, (body) => {
    const current = body?.detail?.error?.current;
    return current ? { current } : undefined;
  }).catch(worded(REFUSALS));
}

/** Reads an `idempotency_conflict`. Few sends meet one, so its code comes when it is needed. */
async function earlierSend(conflict: Response, request: ThreadMessageRequest) {
  const reader = await import('./earlierSend').catch(() => {
    // Without a message of its own, the page says that the message could not be sent.
    throw new APIError('conflict_unread', '');
  });
  return reader.readEarlierSend(conflict, request);
}

export async function submitThreadMessage(
  threadId: string,
  body: ThreadMessageRequest,
  options: {
    /** A key the caller keeps for this action; without one a pending key is kept per thread. */
    requestId?: string;
  } = {},
): Promise<ThreadMessageResultApi> {
  const request = { ...body, prompt: body.prompt.trim() };
  const send = (key: string) =>
    fetchWithAuth(`${threadPath(threadId)}/messages`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
      body: JSON.stringify(request),
    });
  if (options.requestId !== undefined) return queueJson(await send(options.requestId));
  return submitOnce(`agent-message-request-thread:${threadId}`, send, {
    read: queueJson<ThreadMessageResultApi>,
    earlier: (conflict) => earlierSend(conflict, request),
  });
}

export async function editPendingMessage(
  threadId: string,
  messageId: string,
  revision: number,
  changes: PendingMessageEdit,
): Promise<ThreadMessageResultApi> {
  return queueJson(
    await fetchWithAuth(
      messagePath(threadId, messageId),
      jsonRequest('PATCH', { revision, ...changes }),
    ),
  );
}

/** The uploads it held go back to being staged, where they count against their owner's quota. */
export async function deletePendingMessage(
  threadId: string,
  messageId: string,
  revision: number,
): Promise<ThreadMessageResultApi> {
  return queueJson(
    await fetchWithAuth(
      `${messagePath(threadId, messageId)}?revision=${encodeURIComponent(String(revision))}`,
      { method: 'DELETE' },
    ),
  );
}

/** With nothing running this is an ordinary send. */
export async function sendPendingMessageNow(
  threadId: string,
  messageId: string,
  revision: number,
): Promise<ThreadMessageResultApi> {
  return queueJson(
    await fetchWithAuth(
      `${messagePath(threadId, messageId)}/send-now`,
      jsonRequest('POST', { revision }),
    ),
  );
}

export async function resumeThreadQueue(threadId: string): Promise<ThreadMessageResultApi> {
  return queueJson(
    await fetchWithAuth(`${threadPath(threadId)}/queue/resume`, {
      method: 'POST',
    }),
  );
}

/** Every field is sent. */
export type ThreadQueueApi = Required<PendingQueue>;

export async function getThreadQueue(
  threadId: string,
  signal?: AbortSignal,
): Promise<ThreadQueueApi> {
  return queueJson(await fetchWithAuth(`${threadPath(threadId)}/messages`, { signal }));
}
