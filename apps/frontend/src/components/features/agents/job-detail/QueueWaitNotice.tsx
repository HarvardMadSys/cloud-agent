'use client';

import { useT } from '@/components/providers';
import { getQueueStatus, type OwnerQueueStatus } from '@/lib/api/queueStatus';
import { useEffect, useState } from 'react';

/** How often a waiting turn asks again; the server answers from a 15 s look. */
export const QUEUE_STATUS_POLL_MS = 30_000;

const NOTHING_KNOWN: OwnerQueueStatus = { stalled: null, at_running_turn_cap: false };

/**
 * Why turn `jobId` is not starting, asked while `waiting` and forgotten after.
 *
 * A failed read keeps the last answer rather than claiming an outage: the
 * reason is only shown when the server says it.
 */
export function useQueueStatus(jobId: string, waiting: boolean): OwnerQueueStatus {
  const [status, setStatus] = useState(NOTHING_KNOWN);
  useEffect(() => {
    setStatus(NOTHING_KNOWN);
    if (!waiting) return;
    const controller = new AbortController();
    const read = () => {
      getQueueStatus(jobId, controller.signal)
        .then((next) => {
          if (!controller.signal.aborted) setStatus(next);
        })
        .catch(() => undefined);
    };
    read();
    const timer = setInterval(read, QUEUE_STATUS_POLL_MS);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [jobId, waiting]);
  return status;
}

const STALL_TEXT = {
  execution_unconfigured: 'jobPage.queueStall.executionUnconfigured',
  queued_without_host: 'jobPage.queueStall.noHost',
  queue_not_starting: 'jobPage.queueStall.notStarting',
} as const;

/**
 * The queued turn's "Waiting to start" line, with the reason when there is one.
 *
 * Turns stalled for everyone are a warning. An owner whose other turns take
 * all their places is ordinary, so it only changes the line's words.
 */
export function QueueWaitNotice({ jobId, waiting }: { jobId: string; waiting: boolean }) {
  const t = useT();
  const { stalled: stall, at_running_turn_cap: atCap } = useQueueStatus(jobId, waiting);
  if (!waiting) return null;
  if (!stall) {
    return (
      <div className="flex items-center gap-2 py-1 text-[13px] text-gray-500 dark:text-gray-400">
        <span className="h-2 w-2 animate-pulse rounded-full bg-gray-400 dark:bg-gray-600" />
        {t(atCap ? 'jobPage.waitingForOwnTasks' : 'jobPage.waitingToStart')}
      </div>
    );
  }
  return (
    <div
      role="status"
      data-stall={stall}
      className="my-1 flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-[13px] text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/40 dark:text-amber-200"
    >
      <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-amber-500" />
      <span>
        <span className="font-medium">{t('jobPage.queueStall.title')}</span> {t(STALL_TEXT[stall])}
      </span>
    </div>
  );
}
