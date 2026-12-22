import { useCallback, useState } from 'react';

/**
 * The attempt whose steps the transcript shows: the newest one, until the reader picks another.
 * Another turn or a newer attempt ends the reader's choice in the same render, so no frame is
 * drawn with the number of an attempt that is not on screen.
 */
export function useSelectedAttempt(jobId: string, liveAttempt: number) {
  const scope = `${jobId}:${liveAttempt}`;
  const [picked, setPicked] = useState({ scope, attemptNo: liveAttempt });
  const select = useCallback((attemptNo: number) => setPicked({ scope, attemptNo }), [scope]);
  return [picked.scope === scope ? picked.attemptNo : liveAttempt, select] as const;
}
