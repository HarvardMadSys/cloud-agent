// Which results of their conversations the reader has seen, as this browser keeps it. Pages mark a
// conversation read here; the sidebar shows what is unread and keeps the account's copy in step.
import { isActiveConversationState } from './conversationJob';
import type { AgentJob } from './types';

const COMPLETED_STATES = new Set(['done', 'needs_review', 'failed', 'cancelled']);
/** The part of a conversation's row that says which result there is to read. */
interface ReadRow {
  key: string;
  job: Pick<AgentJob, 'id' | 'state' | 'conversationState' | 'currentAttemptId' | 'turnNo'>;
}
interface Receipt {
  jobId: string;
  attemptId: number | null;
  turnNo: number | null;
}
export type Receipts = Record<string, Receipt>;
interface ReadCache {
  receipts: Receipts;
  acknowledged: Receipts;
}
export interface ReadEventDetail {
  userId: string | undefined;
  receipts: Receipts;
  key: string;
}
export const CONVERSATION_READ_EVENT = 'agent:conversation-read';
export const conversationReadStorageKey = (userId: string) =>
  `agents.sidebar.read.${encodeURIComponent(userId)}`;

const numberOrNull = (value: unknown): number | null =>
  typeof value === 'number' && Number.isSafeInteger(value) && value > 0 ? value : null;

/** Attempt identity is consistent between list and detail, unlike execution telemetry. */
export function completionReceipt(row: ReadRow): Receipt | null {
  const state = row.job.conversationState;
  if (isActiveConversationState(state)) return null;
  if (!COMPLETED_STATES.has(row.job.state)) return null;
  return {
    jobId: row.job.id,
    attemptId: numberOrNull(row.job.currentAttemptId),
    turnNo: numberOrNull(row.job.turnNo),
  };
}
export function covers(read: Receipt | undefined, completion: Receipt): boolean {
  if (!read) return false;
  if (read.turnNo !== null && completion.turnNo !== null && read.turnNo > completion.turnNo)
    return true;
  if (read.jobId !== completion.jobId) return false;
  // A cancellation before an attempt starts has no new execution result.
  return (read.attemptId ?? 0) >= (completion.attemptId ?? 0);
}
export function advances(before: Receipts, after: Receipts): boolean {
  return Object.entries(after).some(([key, receipt]) => !covers(before[key], receipt));
}
/** A stale tab or a late network response can only advance progress. */
export function mergeReceipts(local: Receipts, incoming: Receipts): Receipts {
  const merged = { ...local };
  for (const [key, receipt] of Object.entries(incoming)) {
    if (!covers(merged[key], receipt)) merged[key] = receipt;
  }
  return merged;
}
function parseReceipts(data: unknown): Receipts {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return {};
  const receipts: Receipts = {};
  for (const [key, value] of Object.entries(data)) {
    if (
      !value ||
      typeof value !== 'object' ||
      !('jobId' in value) ||
      typeof value.jobId !== 'string' ||
      !value.jobId ||
      value.jobId.length > 128 ||
      value.jobId.includes('\0')
    )
      continue;
    receipts[key] = {
      jobId: value.jobId,
      attemptId: numberOrNull('attemptId' in value ? value.attemptId : null),
      turnNo: numberOrNull('turnNo' in value ? value.turnNo : null),
    };
  }
  return receipts;
}
export function parseCache(raw: string | null): ReadCache {
  try {
    const data = JSON.parse(raw ?? 'null');
    if (data?.version === 2)
      return {
        receipts: parseReceipts(data.receipts),
        acknowledged: parseReceipts(data.acknowledged),
      };
  } catch {
    // Ignore malformed browser caches.
  }
  return { receipts: {}, acknowledged: {} };
}
export function storedCache(userId: string | undefined): ReadCache {
  try {
    return parseCache(userId ? localStorage.getItem(conversationReadStorageKey(userId)) : null);
  } catch {
    return parseCache(null);
  }
}
/** Keep progress and server acknowledgments together so other tabs cannot echo cloud reads. */
export function persistCache(userId: string | undefined, incoming: ReadCache): ReadCache {
  const stored = storedCache(userId);
  const merged = {
    receipts: mergeReceipts(stored.receipts, incoming.receipts),
    acknowledged: mergeReceipts(stored.acknowledged, incoming.acknowledged),
  };
  if (
    userId &&
    (advances(stored.receipts, merged.receipts) ||
      advances(stored.acknowledged, merged.acknowledged))
  ) {
    try {
      localStorage.setItem(
        conversationReadStorageKey(userId),
        JSON.stringify({ version: 2, ...merged }),
      );
    } catch {
      // Usable in memory when storage is blocked.
    }
  }
  return merged;
}
/** Results that a press on their row marked read, by conversation, until their page is there. */
const pressedUnread = new Map<string, string>();

export function recordCompletion(
  row: ReadRow,
  userId: string | undefined,
  local: Receipts,
): Receipts {
  const completion = completionReceipt(row);
  if (!completion) return local;
  const receipts = mergeReceipts(local, storedCache(userId).receipts);
  if (!covers(receipts[row.key], completion)) receipts[row.key] = completion;
  const saved = persistCache(userId, { receipts, acknowledged: {} });
  window.dispatchEvent(
    new CustomEvent<ReadEventDetail>(CONVERSATION_READ_EVENT, {
      detail: { userId, receipts: saved.receipts, key: row.key },
    }),
  );
  return saved.receipts;
}

/** Detail views can mark a completion read even while its sidebar row is not rendered. */
export function markConversationRead(row: ReadRow, userId?: string): void {
  if (completionReceipt(row)) recordCompletion(row, userId, {});
}

/**
 * Whether a page that opens now shows this completion to its reader for the first time. Unknown
 * where the browser keeps nothing, so there it is not.
 */
export function isFirstLook(row: ReadRow, userId?: string): boolean {
  const completion = completionReceipt(row);
  if (!completion || !userId) return false;
  if (pressedUnread.get(row.key) === completion.jobId) return true;
  try {
    localStorage.getItem(conversationReadStorageKey(userId));
  } catch {
    return false;
  }
  return !covers(storedCache(userId).receipts[row.key], completion);
}

/** The reader opens a result by its row, which marks it read before its page is there. */
export function keepFirstLook(key: string, jobId: string): void {
  pressedUnread.set(key, jobId);
}

/** The conversation's page is there, so the next opening is not the first look. */
export function endFirstLook(key: string): void {
  pressedUnread.delete(key);
}
