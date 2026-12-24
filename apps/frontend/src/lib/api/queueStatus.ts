import { getJson, withQuery } from './request';

type QueueStall = 'execution_unconfigured' | 'queued_without_host' | 'queue_not_starting';

export interface OwnerQueueStatus {
  stalled: QueueStall | null;
  /** False while `stalled` is set. */
  at_running_turn_cap: boolean;
  /** The server has no room to save the chat's files. False while `stalled` is set. */
  waits_for_disk_space: boolean;
  /** It needs a new sandbox, and every server is short of storage for one. */
  waits_for_sandbox_storage: boolean;
  /** The last restore of the chat's sandbox failed. False while `stalled` is set. */
  sandbox_restore_failed: boolean;
}

export interface AdminQueueStatus {
  /** Empty when turns are starting. */
  alarm: string;
  queue: Record<string, number>;
}

/** `jobId`, the waiting turn, is not counted among the caller's running turns. */
export async function getQueueStatus(
  jobId: string,
  signal?: AbortSignal,
): Promise<OwnerQueueStatus> {
  return getJson(withQuery('/v1/agent/queue-status', { job_id: jobId }), signal);
}

export async function getAdminQueueStatus(signal?: AbortSignal): Promise<AdminQueueStatus> {
  return getJson('/admin/agent/queue-status', signal);
}
