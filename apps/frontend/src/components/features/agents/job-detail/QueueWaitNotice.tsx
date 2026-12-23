'use client';

import { useT } from '@/components/providers';
import { getQueueStatus, type OwnerQueueStatus } from '@/lib/api/queueStatus';
import { Callout } from '@/components/ui/Callout';
import { useEffect, useState, type ReactNode } from 'react';

/** The server answers from a 15 s look. */
export const QUEUE_STATUS_POLL_MS = 30_000;

const NOTHING_KNOWN: OwnerQueueStatus = {
  stalled: null,
  at_running_turn_cap: false,
  waits_for_disk_space: false,
};

/**
 * Why turn `jobId` is not starting, asked while `waiting`. A failed read keeps the last answer
 * rather than claiming an outage. When a server took the turn and hands it back, the last answer
 * shows until the next one, which is asked for at once.
 */
function useQueueStatus(jobId: string, waiting: boolean): OwnerQueueStatus {
  const [last, setLast] = useState({ jobId, status: NOTHING_KNOWN });
  useEffect(() => {
    if (!waiting) return;
    const controller = new AbortController();
    const read = () => {
      getQueueStatus(jobId, controller.signal)
        .then((next) => {
          if (!controller.signal.aborted) setLast({ jobId, status: next });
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
  return last.jobId === jobId ? last.status : NOTHING_KNOWN;
}

const STALL_TEXT = {
  execution_unconfigured: 'jobPage.queueStall.executionUnconfigured',
  queued_without_host: 'jobPage.queueStall.noHost',
  queue_not_starting: 'jobPage.queueStall.notStarting',
  disk_full: 'jobPage.queueStall.diskFull',
} as const;

/** What a turn no host has taken yet is waiting for. */
export function WaitingLine({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-center gap-2 py-1 text-[13px] text-secondary">
      <span className="h-2 w-2 animate-pulse rounded-full bg-gray-400 dark:bg-gray-600" />
      {children}
    </div>
  );
}

/**
 * The queued turn's "Waiting to start" line, with the reason when there is one. Only what an
 * administrator has to put right is a warning.
 */
export function QueueWaitNotice({ jobId, waiting }: { jobId: string; waiting: boolean }) {
  const t = useT();
  const {
    stalled,
    at_running_turn_cap: atCap,
    waits_for_disk_space: diskFull,
  } = useQueueStatus(jobId, waiting);
  const stall = stalled ?? (diskFull ? 'disk_full' : null);
  if (!waiting) return null;
  if (!stall) {
    return (
      <WaitingLine>
        {t(atCap ? 'jobPage.waitingForOwnTasks' : 'jobPage.waitingToStart')}
      </WaitingLine>
    );
  }
  return (
    <Callout role="status" data-stall={stall} className="my-1 flex items-start gap-2 text-[13px]">
      <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-amber-500" />
      <span>
        <span className="font-medium">{t('jobPage.queueStall.title')}</span> {t(STALL_TEXT[stall])}
      </span>
    </Callout>
  );
}
