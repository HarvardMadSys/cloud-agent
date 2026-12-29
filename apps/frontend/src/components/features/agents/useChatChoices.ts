'use client';

import { useState } from 'react';
import { useRead } from '@/components/providers/useRead';
import { useAction } from '@/lib/useAction';
import type { KeptRead } from '@/lib/query/keptRead';
import { getErrorMessage } from '@/lib/utils/errors';

/**
 * What an existing chat may use, such as its MCP or SSH servers, and the change a switch makes to
 * it on the server. `atOnce` reads it as soon as that is true; otherwise the first `reload` does.
 *
 * Declare the read with `most: 0`, so that none is kept for the next visit: a change sends what was
 * read along with it, and what an earlier visit read could undo a change made since.
 */
export function useChatChoices<T>(
  choices: KeptRead<T, [threadId: string]>,
  threadId: string | undefined,
  { atOnce }: { atOnce: boolean },
) {
  const active = atOnce && Boolean(threadId);
  const read = useRead(choices, [threadId ?? ''], { active });
  const { busy, error, run, clear } = useAction();
  const saving = busy !== false;
  /** How many reads had failed when a change was last sent: what they said goes away with it. */
  const [settled, setSettled] = useState(0);
  const unread = read.failures > settled && read.error !== null;
  const failed = error ?? (unread ? getErrorMessage(read.error) : null);
  const loading = read.refreshing || (active && read.loading);

  return {
    /** Null until they are read: no switch is shown before it is known. */
    data: read.data,
    loading,
    saving,
    error: loading ? null : failed,
    reload: () => {
      if (!threadId || saving) return;
      clear();
      void read.refresh();
    },
    /** Sends a change, whose answer is what the chat may use from then on. */
    change: async (send: (threadId: string) => Promise<T>) => {
      if (!threadId) return;
      await run(async () => {
        // Lets go of a read under way, which may have been sent before the change.
        read.replace((old) => old as T);
        setSettled(read.failures);
        const answer = await send(threadId);
        read.replace(() => answer);
      });
    },
  };
}
