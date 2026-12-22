'use client';

import { useEffect, useState } from 'react';

import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied } from '../shared';

/** What a read answered, and which read and `nonce` it answers. */
interface Answer<T> {
  read: (signal: AbortSignal) => Promise<T>;
  nonce: number;
  data: T | null;
  error: string | null;
}

/**
 * One admin read. `nonce` is what Refresh changes. A failed refresh keeps the previous answer; a
 * new `read`, or a refused session, drops it, so one selection's records never sit under another's.
 * That holds from the render that brings the new `read`: an effect would drop the old answer only
 * after it had been drawn once more.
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
