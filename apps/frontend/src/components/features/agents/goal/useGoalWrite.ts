'use client';

import { useCallback } from 'react';
import { useT } from '@/components/providers';
import { failure, say } from '@/lib/i18n/translate';
import { useAction, type Action } from '@/lib/useAction';
import { isGoalRevisionConflict } from './goalApi';

/**
 * One goal write at a time. Every write re-reads the conversation, a refused one too: the revision
 * on screen is what the server just refused.
 */
export function useGoalWrite(onChanged: () => void): Action<never> {
  const t = useT();
  const { run, ...write } = useAction((cause) => say(t, failure(cause, 'goal.actionFailed')));
  const writeGoal = useCallback(
    (action: () => Promise<unknown>) =>
      run(async () => {
        try {
          await action();
        } catch (cause) {
          if (isGoalRevisionConflict(cause)) onChanged();
          throw cause;
        }
        onChanged();
      }),
    [run, onChanged],
  );
  return { ...write, run: writeGoal };
}
