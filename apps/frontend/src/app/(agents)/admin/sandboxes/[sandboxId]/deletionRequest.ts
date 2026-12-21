import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import {
  deleteBlockedReason,
  deletionBusyReason,
  discardBlockedReason,
  discardConfirmation,
  idleBlockedReason,
} from '../sandboxActions';

/** What the administrator confirms before a deletion of `sandbox` is requested. */
export function deletionConfirmation(
  sandbox: AdminSandbox,
  memberCount: number,
  { discard, force, resume }: { discard: boolean; force: boolean; resume: boolean },
): string {
  const sessions = `${memberCount} ${memberCount === 1 ? 'session' : 'sessions'}`;
  if (resume)
    return `Resume the existing deletion request for sandbox ${sandbox.id}, shared by ${sessions}? Its original archive/discard choice and any verified archive receipt will be retained.`;
  const verification = force
    ? `Verify the exact retained container shared by ${sessions} is stopped or dead, and idle. The server refuses if that exact container is still running or has activity; this action does not stop a running container. `
    : '';
  const discarded = discardConfirmation(
    sandbox,
    sessions,
    `Permanently delete sandbox ${sandbox.id}, shared by ${sessions}, without uploading it to S3? Workspace files and native session history on the host will be destroyed and cannot be restored. Live native resume will no longer be available. Chat history and the lifecycle audit remain. Container deletion cannot be undone.`,
  );
  const archived = `Archive to S3 and permanently delete sandbox ${sandbox.id}, shared by ${sessions}? Workspace files and native session history will be uploaded to S3 and verified before the retained container is deleted. Live native resume will no longer be available. Chat history and the lifecycle audit remain. Container deletion cannot be undone.`;
  return verification + (discard ? discarded : archived);
}

/**
 * Why each of the detail page's two delete buttons may not request a deletion
 * of `sandbox` (null when it may), and whether the delete button offers to
 * verify that a sandbox still recorded as running is stopped (`forceDelete`),
 * which sets its label and the confirmation text.
 */
export function deletionControls(
  sandbox: AdminSandbox | undefined,
  serverNow: number,
  deletionPending: boolean,
  deletionComplete: boolean,
): { forceDelete: boolean; deleteBlocked: string | null; discardBlocked: string | null } {
  const idleBlocked = idleBlockedReason(sandbox);
  const forceDelete = Boolean(
    sandbox &&
    sandbox.state === 'running' &&
    !deletionPending &&
    !deletionComplete &&
    sandbox.container_id,
  );
  const deleteBlocked = !sandbox
    ? 'Load the current sandbox before deleting it.'
    : (deletionBusyReason(sandbox) ?? deleteBlockedReason(sandbox, serverNow));
  const discardBlocked = discardBlockedReason(sandbox, deleteBlocked, null, idleBlocked, serverNow);
  return { forceDelete, deleteBlocked, discardBlocked };
}
