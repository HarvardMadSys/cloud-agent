import { useEffect, useRef, useState } from 'react';
import { hashKey } from '@tanstack/react-query';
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
  const key = hashKey(resource.keyOf(account ?? '', ...args));
  /** The key that was changed here, until an answer shows it. */
  const changedKey = useRef<string | null>(null);
  // `useRead` reads another key itself, and this one again once it is back.
  useEffect(
    () => () => {
      changedKey.current = null;
    },
    [key],
  );
  /** The key whose read after a change has failed. */
  const [staleKey, setStaleKey] = useState<string | null>(null);
  const retried = useRef(false);
  const reads = useRef(0);

  const refresh = async () => {
    const number = ++reads.current;
    const answer = await read.refresh();
    // Another took its place, as a change does with the one that Retry sent: that one's end counts.
    if (number !== reads.current) return null;
    if (answer === null) {
      setStaleKey(changedKey.current);
      return null;
    }
    changedKey.current = null;
    setStaleKey(null);
    if (retried.current) onRetried();
    retried.current = false;
    return answer;
  };
  const forget = () => resource.forget(account, ...args);

  return {
    ...read,
    outdated: staleKey === key && read.error !== null,
    refresh,
    retry: () => {
      retried.current = true;
      return refresh();
    },
    /** After a change that this page is not to read again itself. */
    forget,
    /** After a change: reads again, as `refresh`. */
    changed: () => {
      forget();
      changedKey.current = key;
      return refresh();
    },
  };
}
