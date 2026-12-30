'use client';

import { useT } from '@/components/providers';
import { getQueueStatus, type OwnerQueueStatus } from '@/lib/api/queueStatus';
import { pollWhileVisible } from '@/lib/visiblePolling';
import { useEffect, useState } from 'react';
import { DeferredQueueStallNotice } from './DeferredQueueStallNotice';
import type { QueueStall } from './QueueStallNotice';
import { WaitingLine } from './WaitingLine';

/** The server answers from a 15 s look. */
export const QUEUE_STATUS_POLL_MS = 30_000;

const NOTHING_KNOWN: OwnerQueueStatus = {
  stalled: null,
  at_running_turn_cap: false,
  waits_for_server_update: false,
  waits_for_removed_server: false,
  waits_for_disk_space: false,
  waits_for_sandbox_storage: false,
  waits_for_server_slot: false,
  sandbox_restore_failed: false,
};

/**
 * Why turn `jobId` is not starting, asked while `waiting` and the page is visible. A failed read
 * keeps the last answer rather than claiming an outage. When a server took the turn and hands it
 * back, the last answer shows until the next one, which is asked for at once.
 */
function useQueueStatus(jobId: string, waiting: boolean): OwnerQueueStatus {
  const [last, setLast] = useState({ jobId, status: NOTHING_KNOWN });
  useEffect(() => {
    if (!waiting) return undefined;
    return pollWhileVisible(async (signal) => {
      const next = await getQueueStatus(jobId, signal).catch(() => null);
      if (next && !signal.aborted) setLast({ jobId, status: next });
      return QUEUE_STATUS_POLL_MS;
    });
  }, [jobId, waiting]);
  return last.jobId === jobId ? last.status : NOTHING_KNOWN;
}

function stallOf(status: OwnerQueueStatus): QueueStall | null {
  if (status.waits_for_removed_server) return 'server_removed';
  if (status.waits_for_server_update) return 'server_update';
  if (status.stalled) return status.stalled;
  if (status.waits_for_sandbox_storage) return 'storage_low';
  if (status.sandbox_restore_failed) return 'restore_failed';
  return status.waits_for_disk_space ? 'disk_full' : null;
}

/** What the turn waits for when nothing is wrong: a turn to end, or its place in the queue. */
function waitingText(status: OwnerQueueStatus) {
  if (status.at_running_turn_cap) return 'jobPage.waitingForOwnTasks';
  return status.waits_for_server_slot ? 'jobPage.waitingForServerSlot' : 'jobPage.waitingToStart';
}

/**
 * The queued turn's "Waiting to start" line, with the reason when there is one. Only what an
 * administrator has to put right is a warning.
 */
export function QueueWaitNotice({ jobId, waiting }: { jobId: string; waiting: boolean }) {
  const t = useT();
  const status = useQueueStatus(jobId, waiting);
  const stall = stallOf(status);
  if (!waiting) return null;
  // A new task would wait too while nothing starts, and while the owner is at their own limit.
  const elsewhere = !status.stalled && !status.at_running_turn_cap;
  if (stall) return <DeferredQueueStallNotice stall={stall} elsewhere={elsewhere} />;
  return <WaitingLine>{t(waitingText(status))}</WaitingLine>;
}
