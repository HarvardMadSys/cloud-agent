'use client';

import { useEffect, useState } from 'react';

import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied } from '../shared';

/** What a read answered, and which read and `nonce` it answers. */
interface Answer<T> {
  read: (signal: AbortSignal) => Promise<T>;
  /** Null once the read has been paused and asked for again: the answer is kept, not current. */
  nonce: number | null;
  data: T | null;
  error: string | null;
}

/**
 * One admin read. `nonce` is what Refresh changes. A failed refresh keeps the previous answer; a
 * new `read`, or a refused session, drops it, so one selection's records never sit under another's.
 * That holds from the render that brings the new `read`: an effect would drop the old answer only
 * after it had been drawn once more. It holds for a selection gone back to as well, which is read
 * afresh.
 */
export function useAdminRead<T>(
  read: (signal: AbortSignal) => Promise<T>,
  nonce: number,
  onDenied: () => void,
  enabled = true,
): {
  data: T | null;
  error: string | null;
  loading: boolean;
  stale: boolean;
  /** Whether this read has answered or failed before, which a Refresh does not undo. */
  answered: boolean;
} {
  const [answer, setAnswer] = useState<Answer<T> | null>(null);
  const [asked, setAsked] = useState({ read, enabled });
  if (asked.read !== read || asked.enabled !== enabled) {
    setAsked({ read, enabled });
    if (asked.read !== read) setAnswer(null);
    else if (enabled) setAnswer((last) => last && { ...last, nonce: null });
  }

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    read(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setAnswer({ read, nonce, data, error: null });
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        if (accessDenied(e)) {
          setAnswer({ read, nonce, data: null, error: null });
          onDenied();
          return;
        }
        const error = getErrorMessage(e);
        setAnswer((last) => ({ read, nonce, data: last?.read === read ? last.data : null, error }));
      });
    return () => controller.abort();
  }, [read, nonce, onDenied, enabled]);

  const own = answer?.read === read ? answer : null;
  const loading = enabled && own?.nonce !== nonce;
  const data = own?.data ?? null;
  const error = loading ? null : (own?.error ?? null);
  const stale = error !== null && data !== null;
  return { data, error, loading, stale, answered: own !== null };
}
