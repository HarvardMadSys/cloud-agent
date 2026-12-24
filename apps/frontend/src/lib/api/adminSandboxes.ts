import type { ApiSchemas } from './generated';
import { getJson, jsonRequest, requestJson, withQuery } from './request';
import type { Sent } from './sent';

export type AdminSandboxResourceUsage = Sent<ApiSchemas['AdminSandboxResourceUsage']>;

/**
 * `disk_limit_mib` zero means no quota; `host_status` is null once no host of that name is
 * registered; `last_incident` is the newest incident's kind within 24 hours, on listed sandboxes
 * only.
 */
export type AdminSandbox = Sent<ApiSchemas['AdminSandbox']>;

export type AdminSandboxState = AdminSandbox['state'];

export type AdminSandboxMember = Sent<ApiSchemas['AdminSandboxMember']>;

export type AdminSandboxDetail = Sent<ApiSchemas['AdminSandboxDetail']>;

type AdminSandboxStopRequest = ApiSchemas['AdminSandboxStopRequest'];

/** Only a cold sandbox, or one whose first container was never made, may name no container. */
type AdminSandboxDeleteRequest = ApiSchemas['AdminSandboxDeleteRequest'];

export type AdminSandboxTrajectoryEvent = Sent<ApiSchemas['AdminSandboxTrajectoryEvent']>;

export type AdminSandboxTrajectory = Sent<ApiSchemas['AdminSandboxTrajectoryPage']>;

type AdminSandboxInventoryRequest = ApiSchemas['AdminSandboxArchiveRequest'];

type AdminSandboxInventoryPage = ApiSchemas['AdminSandboxInventoryPage'];

/**
 * A plain read answers an `AdminSandboxList`; a `sync` read answers an inventory page, which alone
 * carries the change cursor, the mode, removals and host heartbeats, and whose delta has no count.
 */
export type AdminSandboxesPage = Sent<
  Pick<AdminSandboxInventoryPage, 'sandboxes' | 'next_cursor' | 'observed_at' | 'total_count'>
> &
  Partial<
    Sent<
      Pick<
        AdminSandboxInventoryPage,
        'change_cursor' | 'mode' | 'deleted_ids' | 'hosts' | 'reset_required'
      >
    >
  >;

const SANDBOXES = '/admin/agent/sandboxes';

export function getAdminSandboxes(
  filters: {
    cursor?: string;
    limit?: number;
    state?: AdminSandboxState | 'all';
    include_archived?: boolean;
    sync?: boolean;
  } = {},
  signal?: AbortSignal,
): Promise<AdminSandboxesPage> {
  return getJson(withQuery(SANDBOXES, { ...filters, sync: filters.sync || undefined }), signal);
}

export function getAdminSandbox(
  sandboxId: string,
  signal?: AbortSignal,
): Promise<AdminSandboxDetail> {
  return getJson(`${SANDBOXES}/${encodeURIComponent(sandboxId)}`, signal);
}

export function getAdminSandboxTrajectory(
  sandboxId: string,
  filters: { cursor?: string; limit?: number } = {},
  signal?: AbortSignal,
): Promise<AdminSandboxTrajectory> {
  const path = `${SANDBOXES}/${encodeURIComponent(sandboxId)}/trajectory`;
  return getJson(withQuery(path, filters), signal);
}

export function stopAdminSandbox(
  sandboxId: string,
  reviewed: AdminSandboxStopRequest,
  signal?: AbortSignal,
): Promise<AdminSandboxDetail> {
  return postSandboxAction(sandboxId, 'stop', reviewed, signal);
}

export function deleteAdminSandbox(
  sandboxId: string,
  reviewed: AdminSandboxDeleteRequest,
  signal?: AbortSignal,
  force = false,
  discard = false,
): Promise<AdminSandboxDetail> {
  return postSandboxAction(sandboxId, 'delete', reviewed, signal, {
    force: force || undefined,
    discard: discard || undefined,
  });
}

export function archiveAdminSandbox(
  sandboxId: string,
  reviewed: AdminSandboxInventoryRequest,
  signal?: AbortSignal,
  stale = false,
): Promise<AdminSandboxDetail> {
  return postSandboxAction(sandboxId, 'archive', reviewed, signal, { stale: stale || undefined });
}

export function restoreAdminSandbox(
  sandboxId: string,
  reviewed: AdminSandboxInventoryRequest,
  signal?: AbortSignal,
): Promise<AdminSandboxDetail> {
  return postSandboxAction(sandboxId, 'restore', reviewed, signal);
}

/** Lets a lost sandbox be restored from its checkpoint again. */
export function restoreAdminSandboxCheckpoint(
  sandboxId: string,
  reviewed: AdminSandboxInventoryRequest,
  signal?: AbortSignal,
): Promise<AdminSandboxDetail> {
  return postSandboxAction(sandboxId, 'restore-checkpoint', reviewed, signal);
}

function postSandboxAction(
  sandboxId: string,
  operation: 'stop' | 'archive' | 'restore' | 'restore-checkpoint' | 'delete',
  reviewed: AdminSandboxStopRequest | AdminSandboxInventoryRequest,
  signal?: AbortSignal,
  options: Record<string, true | undefined> = {},
): Promise<AdminSandboxDetail> {
  return requestJson(
    withQuery(`${SANDBOXES}/${encodeURIComponent(sandboxId)}/${operation}`, options),
    jsonRequest('POST', reviewed, signal),
  );
}
