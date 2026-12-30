import { useCallback, useEffect, useRef, useState } from 'react';
import {
  listAgentReadReceipts,
  saveAgentReadReceipts,
  type AgentReadReceiptApi,
} from '@/lib/api/agents/readReceipts';
import {
  CONVERSATION_READ_EVENT,
  advances,
  completionReceipt,
  conversationReadStorageKey,
  covers,
  isFirstLook,
  keepFirstLook,
  mergeReceipts,
  parseCache,
  persistCache,
  recordCompletion,
  storedCache,
  type ReadEventDetail,
  type Receipts,
} from '../conversationReceipts';
import type { SidebarConversation } from './useConversationList';

const READ_RECEIPT_BATCH_SIZE = 200;
/** Returning to the tab fires `visibilitychange` and `focus` together: that is one return. */
const RETURN_DEDUPE_MS = 2_000;

interface ReadState {
  userId: string | undefined;
  receipts: Receipts;
}

function fromApi(receipts: AgentReadReceiptApi[]): Receipts {
  return Object.fromEntries(
    receipts.map((receipt) => [
      receipt.thread_id,
      { jobId: receipt.job_id, attemptId: receipt.attempt_id, turnNo: receipt.turn_no },
    ]),
  );
}

/** Remember only completions the user opened; listing history does not mark it read. */
export function useConversationReadState(userId?: string): {
  ready: boolean;
  isReady: (row: SidebarConversation) => boolean;
  isUnread: (row: SidebarConversation) => boolean;
  /** `pressed`: the reader opens the row now, and does not have it open already. */
  markRead: (row: SidebarConversation, pressed?: boolean) => void;
} {
  const [state, setState] = useState<ReadState>({ userId, receipts: {} });
  const [readyOwner, setReadyOwner] = useState<string>();
  const [confirmed, setConfirmed] = useState<{ userId?: string; keys: Set<string> }>({
    keys: new Set(),
  });
  const current = useRef(state);
  const owner = useRef(userId);
  owner.current = userId;

  useEffect(() => {
    const cached = storedCache(userId);
    const receipts = mergeReceipts(
      cached.receipts,
      // A child may mark an active completion before this mount effect runs.
      current.current.userId === userId ? current.current.receipts : {},
    );
    current.current = { userId, receipts };
    setState(current.current);
    setReadyOwner(undefined);
    setConfirmed({ userId, keys: new Set() });
    let disposed = false;
    let busy = false;
    let request: AbortController | undefined;
    let acknowledged = cached.acknowledged;
    let queuedRefresh = false;
    let queuedUpload = false;
    let syncCursor: string | undefined;
    const confirmedKeys = new Set<string>();
    const active = () => !disposed && owner.current === userId;
    const apply = (incoming: Receipts, persist = false) => {
      let merged = mergeReceipts(current.current.receipts, incoming);
      if (persist) {
        const saved = persistCache(userId, { receipts: merged, acknowledged });
        merged = saved.receipts;
        acknowledged = saved.acknowledged;
      }
      if (!advances(current.current.receipts, merged)) return;
      current.current = { userId, receipts: merged };
      setState(current.current);
    };
    const applyCloud = (receipts: AgentReadReceiptApi[]) => {
      const cloud = fromApi(receipts);
      acknowledged = mergeReceipts(acknowledged, cloud);
      const known = confirmedKeys.size;
      for (const key of Object.keys(cloud)) confirmedKeys.add(key);
      if (confirmedKeys.size > known) setConfirmed({ userId, keys: new Set(confirmedKeys) });
      apply(cloud, true);
    };
    const sync = async (refresh: boolean) => {
      if (!userId || !active()) return;
      if (busy) {
        queuedRefresh ||= refresh;
        queuedUpload ||= !refresh;
        return;
      }
      busy = true;
      request = new AbortController();
      const controller = request;
      const withTimeout = async <T>(read: () => Promise<T>): Promise<T> => {
        const timeout = window.setTimeout(() => controller.abort(), 15_000);
        try {
          return await read();
        } finally {
          window.clearTimeout(timeout);
        }
      };
      try {
        if (refresh) {
          let cursor = syncCursor;
          do {
            const page = await withTimeout(() => listAgentReadReceipts(cursor, controller.signal));
            if (!active() || page.user_id !== userId) return;
            applyCloud(page.receipts);
            // Never advance from a POST response: other devices may have written revisions before
            // our own upload.
            syncCursor = page.sync_cursor ?? syncCursor;
            cursor = page.next_cursor ?? undefined;
          } while (cursor);
          setReadyOwner(userId);
        }
        // Upload reads recorded while offline or before the server answered. Reads arriving during
        // an upload join the next batch.
        while (active()) {
          const pending = Object.entries(current.current.receipts)
            .filter(([key, receipt]) => !covers(acknowledged[key], receipt))
            .slice(0, READ_RECEIPT_BATCH_SIZE);
          if (!pending.length) break;
          const response = await withTimeout(() =>
            saveAgentReadReceipts(
              pending.map(([, receipt]) => ({
                job_id: receipt.jobId,
                attempt_id: receipt.attemptId,
              })),
              controller.signal,
            ),
          );
          if (!active() || response.user_id !== userId) return;
          // The server ignores obsolete or deleted local records; they must not stall the rest of
          // the upload.
          acknowledged = mergeReceipts(acknowledged, Object.fromEntries(pending));
          applyCloud(response.receipts);
        }
      } catch {
        // Reconnect, focus and periodic refresh retry the local receipt.
      } finally {
        busy = false;
        if (active()) {
          setReadyOwner(userId);
          if (queuedRefresh || queuedUpload) {
            const refreshAgain = queuedRefresh;
            queuedRefresh = queuedUpload = false;
            void sync(refreshAgain);
          }
        }
      }
    };
    const onRead = (event: Event) => {
      const detail = (event as CustomEvent<ReadEventDetail>).detail;
      if (owner.current !== userId || detail?.userId !== userId || !detail.receipts) return;
      const receipt = detail.receipts[detail.key];
      if (!receipt || covers(current.current.receipts[detail.key], receipt)) return;
      apply(detail.receipts);
      void sync(false);
    };
    const onStorage = (event: StorageEvent) => {
      if (
        !userId ||
        owner.current !== userId ||
        (event.key !== conversationReadStorageKey(userId) && event.key !== null)
      )
        return;
      try {
        if (event.storageArea && event.storageArea !== localStorage) return;
      } catch {
        return;
      }
      const cache = parseCache(event.newValue);
      acknowledged = mergeReceipts(acknowledged, cache.acknowledged);
      apply(cache.receipts);
      void sync(false);
    };
    const refresh = () => {
      if (document.visibilityState !== 'hidden') void sync(true);
    };
    let returned: { by: string; at: number } | null = null;
    const onReturn = ({ type }: Event) => {
      const paired =
        returned !== null && returned.by !== type && Date.now() - returned.at < RETURN_DEDUPE_MS;
      const hidden = document.visibilityState === 'hidden';
      returned = paired || hidden ? null : { by: type, at: Date.now() };
      if (!paired) refresh();
    };
    window.addEventListener(CONVERSATION_READ_EVENT, onRead);
    window.addEventListener('storage', onStorage);
    window.addEventListener('focus', onReturn);
    const reconnect = () => void sync(true);
    window.addEventListener('online', reconnect);
    document.addEventListener('visibilitychange', onReturn);
    const timer = window.setInterval(refresh, 30_000);
    void sync(true);
    return () => {
      disposed = true;
      request?.abort();
      window.clearInterval(timer);
      window.removeEventListener(CONVERSATION_READ_EVENT, onRead);
      window.removeEventListener('storage', onStorage);
      window.removeEventListener('focus', onReturn);
      window.removeEventListener('online', reconnect);
      document.removeEventListener('visibilitychange', onReturn);
    };
  }, [userId]);

  const isUnread = useCallback(
    (row: SidebarConversation): boolean => {
      const completion = completionReceipt(row);
      return (
        completion !== null &&
        (state.userId !== userId || !covers(state.receipts[row.key], completion))
      );
    },
    [state, userId],
  );

  const markRead = useCallback(
    (row: SidebarConversation, pressed = false): void => {
      if (owner.current !== userId) return;
      const completion = completionReceipt(row);
      if (!completion) return;
      const local = current.current.userId === userId ? current.current.receipts : {};
      if (covers(local[row.key], completion)) return;
      if (pressed && isFirstLook(row, userId)) keepFirstLook(row.key, completion.jobId);
      const receipts = recordCompletion(row, userId, local);
      current.current = { userId, receipts };
      setState(current.current);
    },
    [userId],
  );

  const ready = !userId || readyOwner === userId;
  const isReady = (row: SidebarConversation) =>
    ready || (confirmed.userId === userId && confirmed.keys.has(row.key));
  return { isUnread, markRead, ready, isReady };
}
