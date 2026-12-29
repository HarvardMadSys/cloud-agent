import { useState } from 'react';
import { useSignedInAccount } from '@/components/providers/AuthProvider';
import { useRead } from '@/components/providers/useRead';
import type { KeptRead } from '@/lib/query/keptRead';

/**
 * `useRead`, for a page that changes what it reads. What was read before a change stays on screen
 * while it is read again, and is `outdated` once that read has failed.
 */
export function useTeamRead<T, A extends readonly unknown[]>(resource: KeptRead<T, A>, args: A) {
  const account = useSignedInAccount();
  const read = useRead(resource, args);
  const { error, refreshing, refresh } = read;
  /** The error on screen when the first change was made that no answer has shown yet. */
  const [before, setBefore] = useState<{ error: unknown } | null>(null);
  if (before && error === null && !refreshing) setBefore(null);
  const forget = () => resource.forget(account, ...args);
  return {
    ...read,
    outdated: before !== null && error !== null && error !== before.error,
    /** After a change that this page is not to read again itself. */
    forget,
    /** After a change: reads again, as `refresh`. */
    changed: () => {
      forget();
      setBefore((first) => first ?? { error });
      return refresh();
    },
  };
}
