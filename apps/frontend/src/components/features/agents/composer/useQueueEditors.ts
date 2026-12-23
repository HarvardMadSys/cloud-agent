import { useEffect, useRef, useState } from 'react';

import type { PendingMessageApi } from '@/lib/api/pendingMessages';

export interface QueueEditor {
  draft: string;
  /** The text the draft started from, to tell when another tab changed it. */
  original: string;
  /**
   * The revision the draft was written against, not the card's latest: that would quietly include
   * another tab's change and let this draft overwrite it.
   */
  revision: number;
  saving: boolean;
  /** Why the last save or cancel did not go through; the draft stays. */
  note: string | null;
  /** Left open on an earlier visit, so it does not take the focus. */
  returned?: boolean;
}

/** Editors open when their conversation left the page, by message, until the reader is back. */
const leftOpen = new Map<string, QueueEditor>();

/** An edit that was saved or given up after its page was left has nothing to come back to. */
export function forgetEditor(messageId: string): void {
  leftOpen.delete(messageId);
}

/**
 * The open editors of a queue, by message. They outlast the page: the message stays held on the
 * server, so its editor must be there when the reader returns.
 */
export function useQueueEditors(messages: readonly PendingMessageApi[]) {
  const [editors, setEditors] = useState<Record<string, QueueEditor>>({});
  const open = useRef(editors);
  useEffect(() => {
    open.current = editors;
  }, [editors]);
  useEffect(
    () => () => {
      for (const [id, editor] of Object.entries(open.current))
        leftOpen.set(id, { ...editor, saving: false, returned: true });
    },
    [],
  );
  useEffect(() => {
    const back = messages.flatMap(({ id }) => {
      const editor = leftOpen.get(id);
      leftOpen.delete(id);
      return editor ? [[id, editor] as const] : [];
    });
    if (back.length) setEditors((current) => ({ ...Object.fromEntries(back), ...current }));
  }, [messages]);
  return [editors, setEditors] as const;
}
