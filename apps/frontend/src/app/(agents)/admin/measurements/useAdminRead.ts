'use client';

import { useEffect, useRef, useState } from 'react';

import { getErrorMessage } from '@/lib/utils/errors';

import { accessDenied } from '../shared';

/**
 * One admin read, with the states a read can end in.
 *
 * The read function and the nonce are the effect's dependencies. The nonce is
 * what Refresh changes: it is handed to the read rather than hidden in a key,
 * so the dependency is the read's identity and not a value the request uses.
 * A failed refresh keeps the previous answer on screen and says so. A new
 * question -- another filter, another sample -- drops it instead, so one
 * selection's records never sit under another's; and a refused session drops
 * it too, because revoked access must not keep showing records.
 */
export function useAdminRead<T>(
  read: (signal: AbortSignal, nonce: number) => Promise<T>,
  nonce: number,
  onDenied: () => void,
  enabled = true,
): { data: T | null; error: string | null; loading: boolean; stale: boolean } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(enabled);
  const asked = useRef(read);

  useEffect(() => {
    if (asked.current !== read) {
      asked.current = read;
      setData(null);
    }
    if (!enabled) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    read(controller.signal, nonce)
      .then((next) => {
        if (!controller.signal.aborted) setData(next);
      })
      .catch((e: unknown) => {
        if (controller.signal.aborted) return;
        if (accessDenied(e)) {
          setData(null);
          onDenied();
          return;
        }
        setError(getErrorMessage(e));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [read, nonce, onDenied, enabled]);

  return { data, error, loading, stale: Boolean(error) && data !== null };
}
