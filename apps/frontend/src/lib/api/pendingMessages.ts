// Sending is one request whatever the conversation is doing: idle, the answer carries `job`; busy,
// the message waits and it carries `pending`. A change to a waiting message names the revision it
// was read at; a stale one is refused with `409 revision_conflict` and the message as it is now
// (`current`). Nothing here retries a conflict.

import { fetchWithAuth } from './client';
import { jsonOrThrowKeeping, jsonRequest } from './request';
import type { AgentJobApi } from './agents';
import { submitOnce } from './agents/idempotency';
import { APIError } from '@/lib/utils/errors';

/** `held`: being edited, or refused by a check (`last_error`). Nothing goes past it. */
type PendingMessageState = 'queued' | 'held' | 'sending';

/** Only the owner's continue clears it. */
export type QueuePausedReason = 'stopped' | 'failed' | 'archived';

interface PendingMessageAttachmentApi {
  id: number;
  path: string;
  size_bytes: number;
}

export interface PendingMessageApi {
  id: string;
  thread_id: string;
  /** Send order, assigned once; an edit never moves it. */
  position: number;
  state: PendingMessageState;
  revision: number;
  prompt: string;
  attachments?: PendingMessageAttachmentApi[];
  model?: string | null;
  /** The source of `model`; null is no model override. */
  model_connection_id?: string | null;
  /** Why the platform held this message instead of sending it. */
  last_error?: string | null;
}

export interface ThreadMessageResultApi {
  pending: PendingMessageApi | null;
  /** The turn this request started: the message just sent, or one that waited before it. */
  job: AgentJobApi | null;
  queue_paused_reason?: QueuePausedReason | null;
  /**
   * Send-now only: why the live turn cannot have it. It still waits, and goes when the turn ends.
   */
  not_delivered_reason?: string | null;
}

export interface ThreadMessageRequest {
  prompt: string;
  /** Require idle chats, empty queues and a published shared workspace. */
  require_idle?: boolean;
  /** The newest turn verified by the caller; required with `require_idle`. */
  expected_latest_job_id?: string;
  /** Omitted inherits the previous turn's skills; `[]` clears them. */
  skill_ids?: number[];
  attachment_ids?: number[];
  model?: string;
  /** Sent only with `model`; omitting both inherits the previous turn's. */
  model_connection_id?: string;
  /** `'auto'` resets an inherited effort; omitted inherits it. */
  reasoning_effort?: string;
}

interface PendingMessageEdit {
  prompt?: string;
  skill_ids?: number[] | null;
  attachment_ids?: number[] | null;
  /** Leave both unset to keep the stored model and its source. */
  model?: string | null;
  model_connection_id?: string | null;
  reasoning_effort?: string | null;
  /** `held` while an editor has it open; `queued` lets it go again. */
  state?: 'held' | 'queued';
}

function threadPath(threadId: string): string {
  return `/v1/agent/threads/${encodeURIComponent(threadId)}`;
}

function messagePath(threadId: string, messageId: string): string {
  return `${threadPath(threadId)}/messages/${encodeURIComponent(messageId)}`;
}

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
  });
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

export interface ThreadQueueApi {
  thread_id: string;
  pending_messages: PendingMessageApi[];
  queue_paused_reason: QueuePausedReason | null;
  latest_job_id: string | null;
  latest_turn_no: number | null;
  latest_job_state: string | null;
  /** Whether a waiting message can be sent into the newest turn while it runs. */
  mid_turn_input_supported?: boolean;
}

export async function getThreadQueue(
  threadId: string,
  signal?: AbortSignal,
): Promise<ThreadQueueApi> {
  return queueJson(await fetchWithAuth(`${threadPath(threadId)}/messages`, { signal }));
}
