'use client';

import { useRead } from '@/components/providers/useRead';
import { useAction } from '@/lib/useAction';
import type { KeptRead } from '@/lib/query/keptRead';
import { getErrorMessage } from '@/lib/utils/errors';

/**
 * What an existing chat may use, such as its MCP or SSH servers, and the change a switch makes to
 * it on the server. `atOnce` reads it as soon as that is true; otherwise the first `reload` does.
 *
 * A change sends the choices along with it, and old ones could undo a change made elsewhere. So
 * each change reads them again first, and nothing is sent where that fails. The read is declared
 * with `most: 0`: nothing is kept for the next visit.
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
    loading: loading && !saving,
    saving,
    error: loading ? null : failed,
    reload: () => {
      if (!threadId || saving) return;
      clear();
      void read.refresh();
    },
    /**
     * Sends a change to what it may use `now`, whose answer is what it may use from then on.
     * `onError` is for a control outside the menu, which shows no `error`.
     */
    change: async (
      send: (threadId: string, now: T) => Promise<T>,
      onError?: (error: string | null) => void,
    ) => {
      if (!threadId) return;
      onError?.(null);
      await run(async () => {
        try {
          const now = await read.refreshOrThrow();
          if (now === null) return;
          const answer = await send(threadId, now);
          read.replace(() => answer);
        } catch (cause) {
          onError?.(getErrorMessage(cause));
          throw cause;
        }
      });
    },
  };
}
