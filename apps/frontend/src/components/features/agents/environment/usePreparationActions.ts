import { useEffect, useRef, useState } from 'react';
import { useT } from '@/components/providers';
import { retryWorkspaceEnvironment, skipWorkspaceStart } from '@/lib/api/environments';
import { failure, say } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import { noAnswer } from '@/lib/utils/errors';

/**
 * What can be done about a failed preparation. It is apart from the panel's other actions, which a
 * Retry does not hold: it is answered when the scripts have ended, which can take minutes.
 */
export function usePreparationActions(
  jobId: string,
  /** The state of the steps as last read. */
  state: string,
  reread: () => void,
) {
  const t = useT();
  const { busy, error, cause, run, clear } = useAction((failed) =>
    say(t, failure(failed, 'common.failed')),
  );
  /** For the poll, which then reads more often. */
  const retrying = useRef(false);
  const [skipArmed, setSkipArmed] = useState(false);
  // A Retry whose connection was lost may still have worked, which the steps then show.
  useEffect(() => {
    if (state === 'ready' && noAnswer(cause)) clear();
  }, [state, cause, clear]);

  return {
    busy: Boolean(busy),
    // The steps that run say more than an error from before.
    error: state === 'preparing' ? null : error,
    retrying,
    skipArmed,
    retry: () =>
      void run(async () => {
        retrying.current = true;
        reread();
        try {
          await retryWorkspaceEnvironment(jobId);
        } finally {
          retrying.current = false;
          reread();
        }
      }),
    skip: () =>
      void run(async () => {
        await skipWorkspaceStart(jobId);
        setSkipArmed(true);
      }),
  };
}
