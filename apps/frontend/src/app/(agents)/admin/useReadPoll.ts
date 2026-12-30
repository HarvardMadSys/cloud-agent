'use client';

import { useCallback, useEffect, useRef } from 'react';

import { awaitsRead, startRead, usePoll } from '@/lib/usePoll';
import type { PollOptions } from '@/lib/visiblePolling';

/**
 * Sends a `useAdminRead` again every `everyMs`; null stops it. The next read drops the answer of
 * the one before, so one that is still out is waited for: where each takes longer than `everyMs`,
 * no answer would ever be shown. Returns what reads again at once.
 */
export function useReadPoll(
  { loading, retry }: { loading: boolean; retry: () => void },
  everyMs: number | null,
  options?: PollOptions,
): () => void {
  const reading = useRef<AbortController | null>(null);
  useEffect(() => {
    reading.current = loading ? startRead() : null;
  }, [loading]);
  const again = useCallback(() => {
    reading.current = startRead();
    retry();
  }, [retry]);
  usePoll(() => (awaitsRead(reading.current) ? undefined : again()), everyMs, options);
  return again;
}
