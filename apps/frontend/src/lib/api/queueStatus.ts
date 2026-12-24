import type { ApiSchemas } from './generated';
import { getJson, withQuery } from './request';

export type OwnerQueueStatus = ApiSchemas['OwnerQueueStatus'];

/** `alarm` is empty when turns are starting. */
export type AdminQueueStatus = ApiSchemas['AdminQueueStatus'];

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
