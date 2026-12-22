'use client';

import { useCallback, useState } from 'react';
import { failure, type Message } from '@/lib/i18n/translate';
import { isGoalRevisionConflict } from './goalApi';

/**
 * One goal write at a time. Every write re-reads the conversation, a refused one too: the revision
 * on screen is what the server just refused. `run` answers whether the write landed.
 */
export function useGoalWrite(onChanged: () => void) {
  const [busy, setBusy] = useState(false);
  // Translated as it is shown, so a change of language says it again.
  const [error, setError] = useState<Message | null>(null);

  const run = useCallback(
    async (action: () => Promise<unknown>): Promise<boolean> => {
      setBusy(true);
      setError(null);
      try {
        await action();
        onChanged();
        return true;
      } catch (cause) {
        setError(failure(cause, 'goal.actionFailed'));
        if (isGoalRevisionConflict(cause)) onChanged();
        return false;
      } finally {
        setBusy(false);
      }
    },
    [onChanged],
  );

  return { busy, error, run, clearError: () => setError(null) };
}
