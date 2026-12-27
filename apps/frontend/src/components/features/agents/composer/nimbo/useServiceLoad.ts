'use client';

import { useQuery } from '@tanstack/react-query';
import { getServiceLoad, type ServiceLoad } from '@/lib/api/serviceLoad';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { usePoll } from '@/lib/usePoll';

export type { ServiceLoad };

/** Twice the time the service keeps one answer, so that a read is never the one before it. */
export const SERVICE_LOAD_EVERY_MS = 60_000;

/** The same for every account: the answer says nothing about the one who asks. */
export const SERVICE_LOAD_KEY = ['service-load'];

/** How long one read may take. One that hangs would leave the last level standing. */
export const SERVICE_LOAD_READ_MS = 20_000;

const LEVELS: readonly unknown[] = ['normal', 'busy', 'full'];

/** One read, given up with an error after `SERVICE_LOAD_READ_MS`, or when `signal` aborts. */
async function readServiceLoad(signal: AbortSignal): Promise<ServiceLoad> {
  const read = new AbortController();
  const stop = () => read.abort();
  signal.addEventListener('abort', stop);
  const timer = setTimeout(stop, SERVICE_LOAD_READ_MS);
  try {
    return await getServiceLoad(read.signal);
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', stop);
  }
}

/** Whether a view read, or failed to, so lately that this one need not. */
function readLately(): boolean {
  const state = appQueryClient.getQueryState(SERVICE_LOAD_KEY);
  const at = Math.max(state?.dataUpdatedAt ?? 0, state?.errorUpdatedAt ?? 0);
  return Date.now() - at < SERVICE_LOAD_EVERY_MS / 2;
}

/**
 * How loaded the service is: `busy` when a task may start slower, `full` when a new one waits.
 *
 * `normal` until the first answer, after a read that failed, and while `enabled` is false, which
 * also sends nothing: pass false where nobody is signed in. Read when the page opens and then
 * every minute while it is shown; a hidden page reads again when it returns, if a read fell due.
 * Views that show it together share the reads.
 */
export function useServiceLoad(enabled = true): ServiceLoad {
  const { data, isError, refetch } = useQuery(
    {
      queryKey: SERVICE_LOAD_KEY,
      enabled,
      staleTime: SERVICE_LOAD_EVERY_MS,
      // Offline a read fails at once, and the level is normal, instead of the last one staying.
      networkMode: 'always',
      queryFn: ({ signal }) => readServiceLoad(signal),
    },
    appQueryClient,
  );
  usePoll(
    // A read another view has out is joined, not cut short.
    () => (readLately() ? undefined : refetch({ cancelRefetch: false })),
    enabled ? SERVICE_LOAD_EVERY_MS : null,
  );
  // A level this client does not know is not one to act on.
  return enabled && !isError && LEVELS.includes(data) ? (data as ServiceLoad) : 'normal';
}
