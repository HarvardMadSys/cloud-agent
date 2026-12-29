import {
  archiveAdminSandbox,
  deleteAdminSandbox,
  restoreAdminSandbox,
  restoreAdminSandboxCheckpoint,
  stopAdminSandbox,
  type AdminSandbox,
  type AdminSandboxDetail,
} from '@/lib/api/adminSandboxes';

const TERMINAL_FRESHNESS_MS = 90_000;
export const REVIEW_FRESHNESS_MS = 90_000;
const HOST_FRESHNESS_MS = 90_000;
/** A host silent this long is gone: the control plane's `SILENT_HOST_HANDOVER_SECONDS`. */
const HOST_GONE_MS = 30 * 60_000;

const CHECKPOINT_ONLY = 'Only its checkpoint in S3 holds this sandbox';
const FILES_LOST =
  'The files saved in its checkpoint are lost to its tasks, and the tasks cannot continue.';

export type SandboxAction = 'stop' | 'archive' | 'restore' | 'delete' | 'discard' | 'recover';

/** The server's clock when it observed a sandbox, in milliseconds; NaN before any. */
export function observedAt(observed: string | undefined): number {
  return Date.parse(observed ?? '');
}

function heartbeatAge(sandbox: AdminSandbox, serverNow: number): number {
  return serverNow - Date.parse(sandbox.host_last_heartbeat_at ?? '');
}

/**
 * Whether the host a cold sandbox names is gone, as the server decides before it
 * deletes the sandbox without that host: no longer registered, removed from the
 * pool (`disabled`), or silent for 30 minutes.
 */
function hostGone(sandbox: AdminSandbox, serverNow: number): boolean {
  return (
    sandbox.host_status === null ||
    sandbox.host_status === 'disabled' ||
    heartbeatAge(sandbox, serverNow) > HOST_GONE_MS
  );
}

/**
 * Whether a sandbox records no container: its first turn ended before there was one, or its
 * last restore failed. Its host confirms that before it is deleted.
 */
export function withoutContainer(sandbox: AdminSandbox): boolean {
  return (
    sandbox.container_id === null &&
    ['provisioning', 'starting', 'lost', 'cold'].includes(sandbox.state)
  );
}

const CLOSED_ACCOUNTS =
  'Tasks of a closed account do not count, so for a suspended owner, close the account.';

/** Why a sandbox without a container may not be deleted while a chat waits for it. */
function awaitedReason(sandbox: AdminSandbox): string | null {
  if (sandbox.awaited === 'restore')
    return `Its tasks can still continue: their next message can restore this sandbox from its checkpoint. To delete the sandbox, first have its tasks deleted. ${CLOSED_ACCOUNTS}`;
  if (sandbox.awaited === 'turn')
    return `A message of one of its tasks waits to run in this sandbox. To delete the sandbox, first have that message stopped or the task deleted. ${CLOSED_ACCOUNTS}`;
  return null;
}

/** Why a cold sandbox whose host may still report cannot be deleted yet. */
function coldWaitReason(sandbox: AdminSandbox, serverNow: number): string {
  const removable =
    sandbox.host_last_heartbeat_at === null || heartbeatAge(sandbox, serverNow) > HOST_FRESHNESS_MS;
  const until = removable
    ? 'Until then, remove it from the list to hide it.'
    : 'Until then, the next message to one of its tasks restores it.';
  return `${CHECKPOINT_ONLY}, so there is nothing to archive, and it can be deleted only once its server ${sandbox.host} is removed from the pool or has been silent for 30 minutes. ${until}`;
}

/**
 * Why a sandbox that has not stopped cannot be removed from inventory or deleted
 * yet. A cold one never stops: only its checkpoint holds it, and the host it
 * names is asked nothing.
 */
export function notStoppedReason(
  sandbox: AdminSandbox | undefined,
  action: 'removing' | 'deleting',
  serverNow: number,
): string {
  const awaited = sandbox && action === 'deleting' ? awaitedReason(sandbox) : null;
  if (awaited) return awaited;
  if (
    sandbox &&
    action === 'deleting' &&
    withoutContainer(sandbox) &&
    !hostGone(sandbox, serverNow)
  )
    return 'This sandbox has no container to archive. Use Delete without archive.';
  if (sandbox?.state !== 'cold')
    return `Wait for the server to confirm a clean stop before ${action} this sandbox.`;
  if (action === 'removing')
    return `${CHECKPOINT_ONLY}, and its server ${sandbox.host} still reports: the next message to one of its tasks restores it. It can be removed from the list once that server is offline.`;
  if (!hostGone(sandbox, serverNow)) return coldWaitReason(sandbox, serverNow);
  return `${CHECKPOINT_ONLY}, so there is no container to archive. Use Delete without archive: no server holds it, so it is deleted at once.`;
}

/**
 * Why Delete without archive is blocked. A cold sandbox is deleted at once,
 * without any host, once the host it names is gone. One without a container has to
 * be idle, and none of its chats may wait for it. Any other sandbox is blocked
 * exactly as Archive and delete is.
 */
export function discardBlockedReason(
  sandbox: AdminSandbox | undefined,
  deleteBlocked: string | null,
  controlsBlocked: string | null,
  idleBlocked: string | null,
  serverNow: number,
): string | null {
  if (sandbox && withoutContainer(sandbox) && !isDeletionComplete(sandbox))
    return controlsBlocked ?? deletionBusyReason(sandbox) ?? idleBlocked ?? awaitedReason(sandbox);
  if (sandbox?.state !== 'cold') return deleteBlocked;
  if (controlsBlocked) return controlsBlocked;
  return hostGone(sandbox, serverNow) ? idleBlocked : coldWaitReason(sandbox, serverNow);
}

/**
 * The confirmation for Delete without archive: `otherwise` unless the sandbox is cold or
 * has no container.
 */
export function discardConfirmation(
  sandbox: AdminSandbox,
  tasks: string,
  otherwise: string,
): string {
  if (withoutContainer(sandbox)) {
    const lost = sandbox.restorable
      ? `${FILES_LOST} Chat history remains, and the checkpoint stays in S3 under the bucket’s lifecycle rules.`
      : 'Its tasks cannot continue. Chat history remains.';
    return `Permanently delete sandbox ${sandbox.id}, shared by ${tasks}? It has no container. If its server is still in the pool, it confirms that first. ${lost}`;
  }
  if (sandbox.state !== 'cold') return otherwise;
  return `Permanently delete sandbox ${sandbox.id}, shared by ${tasks}? ${CHECKPOINT_ONLY}, so it is deleted at once. ${FILES_LOST} Their queued messages fail. Chat history remains, and the checkpoint stays in S3 under the bucket’s lifecycle rules.`;
}

/** Whether a deletion is in progress: pending or archived, and not out of retries. */
export function isDeletionPending(sandbox: AdminSandbox | undefined): boolean {
  const deletionRetryExhausted = Boolean(sandbox?.deletion_retry_exhausted_at);
  return (
    ['pending', 'archived'].includes(sandbox?.deletion_state ?? 'none') && !deletionRetryExhausted
  );
}

function isDeletionComplete(sandbox: AdminSandbox | undefined): boolean {
  return sandbox?.deletion_state === 'deleted';
}

/**
 * Whether Delete without archive takes over the sandbox's deletion, whose archive is not
 * stored yet. The server refuses it while an attempt runs.
 */
export function givesUpArchive(sandbox: AdminSandbox | undefined): boolean {
  return sandbox?.deletion_state === 'pending' && !sandbox.deletion_discard;
}

/** What a deletion in progress waits for; null when none is in progress. */
export function deletionBusyReason(sandbox: AdminSandbox | undefined): string | null {
  return isDeletionPending(sandbox)
    ? sandbox?.deletion_discard
      ? 'Wait for container deletion to finish. No S3 archive is being uploaded.'
      : 'Wait for the S3 archive and container deletion to finish.'
    : null;
}

/** Why no change may be made yet: the details are not loaded, or too old to review. */
export function reviewBlockedReason(
  sandbox: AdminSandbox | undefined,
  observedAtMs: number,
  nowMs: number,
): string | null {
  return !sandbox
    ? 'The sandbox has not been read yet.'
    : nowMs - observedAtMs > REVIEW_FRESHNESS_MS
      ? 'This was read over 90 seconds ago. Check again before changing it.'
      : null;
}

/** What keeps a sandbox from being idle: active turns first, then workspace operations. */
export function idleBlockedReason(sandbox: AdminSandbox | undefined): string | null {
  if (!sandbox) return null;
  const { active_attempt_count: turns, active_operation_count: operations } = sandbox;
  if (turns > 0)
    return turns === 1
      ? 'A turn is running. Wait for it to finish.'
      : `${turns} turns are running. Wait for them to finish.`;
  if (operations > 0)
    return operations === 1
      ? 'A workspace operation is running. Wait for it to finish.'
      : `${operations} workspace operations are running. Wait for them to finish.`;
  return null;
}

/**
 * Whether the inventory lists a sandbox its host no longer reports: one that has
 * neither stopped nor been deleted, whose host never sent a heartbeat or sent
 * none within `HOST_FRESHNESS_MS` by the server's clock.
 */
function isStaleInventoryEntry(sandbox: AdminSandbox | undefined, serverNow: number): boolean {
  const hostHeartbeat = Date.parse(sandbox?.host_last_heartbeat_at ?? '');
  return (
    Boolean(sandbox) &&
    sandbox?.state !== 'stopped' &&
    !isDeletionComplete(sandbox) &&
    (sandbox?.host_last_heartbeat_at === null ||
      (Number.isFinite(serverNow) &&
        Number.isFinite(hostHeartbeat) &&
        serverNow - hostHeartbeat > HOST_FRESHNESS_MS))
  );
}

/**
 * Why the host's terminal report keeps a running, idle sandbox from stopping:
 * it is missing, stale or shows open terminals. Last, the container must be known.
 */
function terminalBlockedReason(
  sandbox: AdminSandbox | undefined,
  serverNow: number,
): string | null {
  const terminalObserved = Date.parse(sandbox?.terminal_count_observed_at ?? '');
  return sandbox?.terminal_count == null || !Number.isFinite(terminalObserved)
    ? 'Terminal activity is unavailable. Check again to ask the server.'
    : !Number.isFinite(serverNow) || serverNow - terminalObserved > TERMINAL_FRESHNESS_MS
      ? 'Terminal activity is stale. Check again to ask the server.'
      : sandbox.terminal_count > 0
        ? 'Close all open terminals before stopping the sandbox.'
        : !sandbox.container_id
          ? 'The current container identity is unavailable.'
          : null;
}

/**
 * Why a sandbox cannot be stopped, once neither the review nor a deletion in
 * progress blocks it.
 */
function stopBlockedReason(detail: AdminSandboxDetail | null, serverNow: number): string | null {
  const sandbox = detail?.sandbox;
  return (
    (sandbox?.state !== 'running' ? 'Only a running idle sandbox can be stopped.' : null) ??
    idleBlockedReason(sandbox) ??
    detail?.terminal_activity_error ??
    terminalBlockedReason(sandbox, serverNow)
  );
}

/**
 * Why a sandbox cannot be removed from inventory or restored to it, once neither
 * the review nor a deletion in progress blocks it. A removed sandbox can always be
 * restored.
 */
function inventoryBlockedReason(
  sandbox: AdminSandbox | undefined,
  serverNow: number,
): string | null {
  const removalBlocked =
    sandbox?.state !== 'stopped' &&
    !isDeletionComplete(sandbox) &&
    !isStaleInventoryEntry(sandbox, serverNow)
      ? notStoppedReason(sandbox, 'removing', serverNow)
      : idleBlockedReason(sandbox);
  return sandbox?.archived_at ? null : removalBlocked;
}

/**
 * Why Archive and delete is blocked, once neither the review nor a deletion in
 * progress blocks it: the sandbox is already deleted, has not stopped, is not
 * idle, or names no retained container.
 */
export function deleteBlockedReason(
  sandbox: AdminSandbox | undefined,
  serverNow: number,
): string | null {
  return (
    (isDeletionComplete(sandbox) ? 'This sandbox has already been deleted.' : null) ??
    (sandbox?.state !== 'stopped' && sandbox?.state !== 'running'
      ? notStoppedReason(sandbox, 'deleting', serverNow)
      : null) ??
    idleBlockedReason(sandbox) ??
    (!sandbox?.container_id ? 'The retained container identity is unavailable.' : null)
  );
}

/**
 * Whether a lost sandbox can be restored from its checkpoint again. A failed deletion left
 * the checkpoint; one that is under way or complete rules it out.
 */
export function isRecoverable(sandbox: AdminSandbox | undefined): boolean {
  return (
    sandbox?.state === 'lost' &&
    sandbox.restorable &&
    sandbox.container_id === null &&
    ['none', 'failed'].includes(sandbox.deletion_state)
  );
}

/** Keep individual and batch controls on the same reviewed eligibility rules. */
export function sandboxActionState(
  detail: AdminSandboxDetail | null,
  observedAtMs: number,
  nowMs: number,
) {
  const sandbox = detail?.sandbox;
  const serverNow = detail
    ? Date.parse(detail.observed_at) + Math.max(0, nowMs - observedAtMs)
    : NaN;
  const deletionRetryExhausted = Boolean(sandbox?.deletion_retry_exhausted_at);
  const deletionPending = isDeletionPending(sandbox);
  const deletionComplete = isDeletionComplete(sandbox);
  const deletionBusy = deletionBusyReason(sandbox);
  const reviewBlocked = reviewBlockedReason(sandbox, observedAtMs, nowMs);
  const idleBlocked = idleBlockedReason(sandbox);
  const staleInventoryEntry = isStaleInventoryEntry(sandbox, serverNow);
  const forceDelete =
    sandbox?.state === 'running' &&
    reviewBlocked === null &&
    deletionBusy === null &&
    !deletionComplete &&
    idleBlocked === null &&
    Boolean(sandbox.container_id);
  const controlsBlocked = reviewBlocked ?? deletionBusy;
  const stopBlocked = controlsBlocked ?? stopBlockedReason(detail, serverNow);
  const inventoryBlocked = controlsBlocked ?? inventoryBlockedReason(sandbox, serverNow);
  const deleteBlocked = controlsBlocked ?? deleteBlockedReason(sandbox, serverNow);
  const discardBlocked = discardBlockedReason(
    sandbox,
    givesUpArchive(sandbox) ? reviewBlocked : deleteBlocked,
    controlsBlocked,
    idleBlocked,
    serverNow,
  );

  return {
    stopBlocked,
    inventoryBlocked,
    deleteBlocked,
    discardBlocked,
    controlsBlocked,
    forceDelete,
    staleInventoryEntry,
    deletionComplete,
    deletionPending,
    deletionRetryExhausted,
  };
}

export function sandboxActionBlocked(
  kind: SandboxAction,
  state: ReturnType<typeof sandboxActionState>,
): string | null {
  return kind === 'stop'
    ? state.stopBlocked
    : kind === 'delete'
      ? state.deleteBlocked
      : kind === 'discard'
        ? state.discardBlocked
        : kind === 'recover'
          ? state.controlsBlocked
          : state.inventoryBlocked;
}

/** The identity and last activity the administrator reviewed, which every action sends. */
export function reviewedIdentity(sandbox: AdminSandbox) {
  return {
    generation: sandbox.generation,
    container_id: sandbox.container_id,
    last_activity_at: sandbox.last_activity_at,
  };
}

/** Submit only the exact identity and activity that the administrator reviewed. */
export function applySandboxAction(
  kind: SandboxAction,
  sandbox: AdminSandbox,
  signal?: AbortSignal,
  staleInventoryEntry = false,
): Promise<AdminSandboxDetail> {
  const reviewed = reviewedIdentity(sandbox);
  if (kind === 'stop') {
    return stopAdminSandbox(
      sandbox.id,
      { ...reviewed, container_id: sandbox.container_id! },
      signal,
    );
  }
  if (kind === 'delete' || kind === 'discard') {
    // A cold sandbox may have no container; every other deletion is blocked without one.
    return deleteAdminSandbox(
      sandbox.id,
      reviewed,
      signal,
      sandbox.state === 'running',
      kind === 'discard',
    );
  }
  if (kind === 'archive') {
    return staleInventoryEntry
      ? archiveAdminSandbox(sandbox.id, reviewed, signal, true)
      : archiveAdminSandbox(sandbox.id, reviewed, signal);
  }
  if (kind === 'recover') return restoreAdminSandboxCheckpoint(sandbox.id, reviewed, signal);
  return restoreAdminSandbox(sandbox.id, reviewed, signal);
}
