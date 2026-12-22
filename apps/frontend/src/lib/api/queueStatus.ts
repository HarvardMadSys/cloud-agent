import { config } from '@/config/env';
import { fetchWithAuth, jsonOrThrow } from './client';

/**
 * Why queued turns are not starting, as the owner of a waiting turn is told
 * (`GET /v1/agent/queue-status`). The reason only: no counts or server names.
 */
export type QueueStall = 'execution_unconfigured' | 'queued_without_host' | 'queue_not_starting';

export interface OwnerQueueStatus {
  stalled: QueueStall | null;
  /** The caller runs as many turns as they may; false while `stalled` is set. */
  at_running_turn_cap: boolean;
}

/** The queue monitor's decision with the counts it was made from, for admins. */
export interface AdminQueueStatus {
  /** Empty when turns are starting; also `queue_health_unavailable`. */
  alarm: string;
  queue: Record<string, number>;
  checked_at: string;
}

/** `jobId` is the waiting turn; it is not counted among the caller's running turns. */
export async function getQueueStatus(
  jobId: string,
  signal?: AbortSignal,
): Promise<OwnerQueueStatus> {
  const response = await fetchWithAuth(
    config.apiBase,
    `/v1/agent/queue-status?${new URLSearchParams({ job_id: jobId })}`,
    { signal, cache: 'no-store' },
  );
  return jsonOrThrow<OwnerQueueStatus>(response);
}

export async function getAdminQueueStatus(signal?: AbortSignal): Promise<AdminQueueStatus> {
  const response = await fetchWithAuth(config.apiBase, '/admin/agent/queue-status', {
    signal,
    cache: 'no-store',
  });
  return jsonOrThrow<AdminQueueStatus>(response);
}
