'use client';

import { useRead } from '@/components/providers/useRead';
import { useAction } from '@/lib/useAction';
import type { KeptRead } from '@/lib/query/keptRead';
import { getErrorMessage } from '@/lib/utils/errors';

/**
 * What an existing chat may use, such as its MCP or SSH servers, and the change a switch makes to
 * it on the server. `atOnce` reads it as soon as that is true; otherwise the first `reload` does.
 *
 * A change sends what was read along with it, and old choices could undo a change made elsewhere.
 * So it reads again first where the last request failed or a read is under way, and the read is
 * declared with `most: 0`: nothing is kept for the next visit.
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
  const failed = error ?? (read.error === null ? null : getErrorMessage(read.error));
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
    /** Sends a change to what it may use `now`, whose answer is what it may use from then on. */
    change: async (send: (threadId: string, now: T) => Promise<T>) => {
      if (!threadId) return;
      await run(async () => {
        const now = failed !== null || loading ? await read.refresh() : read.data;
        if (now === null) return;
        const answer = await send(threadId, now);
        read.replace(() => answer);
      });
    },
  };
}
