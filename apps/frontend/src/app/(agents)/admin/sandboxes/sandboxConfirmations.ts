import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import {
  discardConfirmation,
  givesUpArchive,
  type SandboxAction,
  type sandboxActionState,
} from './sandboxActions';

/** The flags of `sandboxActionState` that decide which confirmation an action asks. */
type ConfirmationFlags = Pick<
  ReturnType<typeof sandboxActionState>,
  'deletionComplete' | 'deletionRetryExhausted' | 'staleInventoryEntry'
>;

/** How many member sessions share a sandbox: "1 session", "2 sessions". */
export function sessionCount(count: number): string {
  return `${count} ${count === 1 ? 'session' : 'sessions'}`;
}

/** What a deleted sandbox leaves: its chat history, and its S3 archive unless it was discarded. */
export function deletedRemains(sandbox: AdminSandbox): string {
  return sandbox.deletion_discard
    ? 'Chat history remains available. It was deleted without an S3 archive.'
    : 'Its S3 archive and chat history remain available.';
}

function stopConfirmation(sandbox: AdminSandbox): string {
  return (
    `Stop the idle sandbox shared by ${sessionCount(sandbox.member_count)}? ` +
    'This stops the container for every member and retains its workspace files. ' +
    'New work is blocked until the host confirms the stop.'
  );
}

/**
 * Archive and delete, or Delete without archive. Resuming a deletion whose retries
 * stopped comes first; a sandbox still recorded as running is verified, not stopped.
 */
function deleteConfirmation(
  kind: 'delete' | 'discard',
  sandbox: AdminSandbox,
  deletionRetryExhausted: boolean,
): string {
  const sessions = sessionCount(sandbox.member_count);
  const stoppedDiscard = `Permanently delete the stopped sandbox shared by ${sessions} without uploading it to S3? Workspace files and native session history on the host will be destroyed and cannot be restored. Live native resume will no longer be available. Chat history remains.`;
  return deletionRetryExhausted && !(kind === 'discard' && givesUpArchive(sandbox))
    ? `Resume the existing deletion request for sandbox ${sandbox.id}, shared by ${sessions}? Its original archive/discard choice and any verified archive receipt will be retained.`
    : kind === 'discard'
      ? sandbox.state === 'running'
        ? `Verify the exact retained container shared by ${sessions} is stopped or dead, and idle, then delete it without an S3 archive? The server refuses if that exact container is still running or has activity; this action does not stop a running container. Workspace files and native session history on the host will be destroyed and will not be uploaded. Live native resume will no longer be available. Chat history remains.`
        : discardConfirmation(sandbox, sessions, stoppedDiscard)
      : sandbox.state === 'running'
        ? `Verify the exact retained container shared by ${sessions} is stopped or dead, and idle, then permanently delete it? ` +
          'The server refuses if that exact container is still running or has activity; this action does not stop a running container. ' +
          'Workspace files and native session history are still uploaded to S3 and verified before deletion. Live native resume will no longer be available. Chat history remains.'
        : `Archive to S3 and permanently delete the stopped sandbox shared by ${sessions}? ` +
          'Workspace files and native session history will be uploaded to S3 and verified before the retained container is deleted for every member. ' +
          'Live native resume will no longer be available. Chat history remains.';
}

/** Remove from inventory: a deleted sandbox, then a stale entry, then a stopped sandbox. */
function removeConfirmation(
  sandbox: AdminSandbox,
  deletionComplete: boolean,
  staleInventoryEntry: boolean,
): string {
  return deletionComplete
    ? `Remove this deleted sandbox from the admin inventory? ${deletedRemains(sandbox)} ` +
        'You can restore its inventory entry using Include removed.'
    : staleInventoryEntry
      ? `Remove the stale sandbox entry shared by ${sessionCount(sandbox.member_count)} from the admin inventory? ` +
        'This removes only the inventory entry. It does not delete any retained container or files and creates no S3 archive. ' +
        'Chat history and recorded native state are retained. ' +
        'If the host reports the sandbox running or new work resumes, the entry returns to the inventory. You can also restore it using Include removed.'
      : `Remove the stopped sandbox shared by ${sessionCount(sandbox.member_count)} from the admin inventory? ` +
        'Workspace files, native sessions, and chat history are retained. ' +
        'Resuming a session returns the sandbox to the inventory. You can also restore it using Include removed.';
}

/**
 * What the administrator confirms before `kind` changes `sandbox`, or null when the
 * action asks nothing: restoring a sandbox to inventory.
 */
export function actionConfirmation(
  kind: SandboxAction,
  sandbox: AdminSandbox,
  { deletionComplete, deletionRetryExhausted, staleInventoryEntry }: ConfirmationFlags,
): string | null {
  if (kind === 'stop') return stopConfirmation(sandbox);
  if (kind === 'delete' || kind === 'discard')
    return deleteConfirmation(kind, sandbox, deletionRetryExhausted);
  if (kind === 'archive') return removeConfirmation(sandbox, deletionComplete, staleInventoryEntry);
  return null;
}
