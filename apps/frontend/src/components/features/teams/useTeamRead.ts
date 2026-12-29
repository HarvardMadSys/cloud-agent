import { useRef, useState } from 'react';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useRead } from '@/components/providers/useRead';
import type { KeptRead } from '@/lib/query/keptRead';

/**
 * `useRead`, for a page that changes what it reads. What was read before a change stays on screen
 * while it is read again, and is `outdated` once that read has failed.
 */
export function useTeamRead<T, A extends readonly unknown[]>(
  resource: KeptRead<T, A>,
  args: A,
  /** After Retry something has been read, and its button is gone. */
  onRetried: () => void,
) {
  const account = useSignedInAccount();
  const read = useRead(resource, args);
  /** How many reads had failed when it was last changed. */
  const [failed, setFailed] = useState(0);
  const outdated = read.failures > failed && resource.last(account, ...args) === null;
  const forget = () => resource.forget(account, ...args);

  const retried = useRef(false);
  /** Whichever read answers: a change drops the one that Retry sent. */
  const answered = async (request: Promise<T | null>) => {
    const answer = await request;
    if (answer !== null && retried.current) {
      retried.current = false;
      onRetried();
    }
    return answer;
  };

  return {
    ...read,
    outdated,
    refresh: () => answered(read.refresh()),
    retry: () => {
      retried.current = true;
      return answered(read.refresh());
    },
    /** After a change that this page is not to read again itself. */
    forget,
    /** After a change: reads again, as `refresh`. */
    changed: () => {
      forget();
      if (!outdated) setFailed(read.failures);
      return answered(read.refresh());
    },
  };
}
