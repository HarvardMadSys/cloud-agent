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
    ? 'Its chat history stays.'
    : 'Its S3 archive and chat history stay.';
}

/** What a deletion whose retries stopped keeps when it goes on. */
export const RESUMED_DELETION =
  'It keeps its first choice to archive or not, and any archive already verified.';

function stopConfirmation(sandbox: AdminSandbox): string {
  return (
    `Stop the idle sandbox shared by ${sessionCount(sandbox.member_count)}? ` +
    'Its workspace files are kept. New work is blocked until the host confirms the stop.'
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
  const verified =
    'The server first verifies that its container is stopped or dead, and idle; it does not stop a running one. ';
  const destroyed =
    'Workspace files and native session history on the host are destroyed and cannot be restored. Chat history remains.';
  const archived =
    'Workspace files and native session history are uploaded to S3 and verified first. Live native resume ends. Chat history remains.';
  if (deletionRetryExhausted && !(kind === 'discard' && givesUpArchive(sandbox)))
    return `Resume the existing deletion request for sandbox ${sandbox.id}, shared by ${sessions}? ${RESUMED_DELETION}`;
  if (kind === 'discard') {
    if (sandbox.state === 'running')
      return `Permanently delete the sandbox shared by ${sessions} without uploading it to S3? ${verified}${destroyed}`;
    const stopped = `Permanently delete the stopped sandbox shared by ${sessions} without uploading it to S3? ${destroyed}`;
    return discardConfirmation(sandbox, sessions, stopped);
  }
  return sandbox.state === 'running'
    ? `Archive to S3 and permanently delete the sandbox shared by ${sessions}? ${verified}${archived}`
    : `Archive to S3 and permanently delete the stopped sandbox shared by ${sessions}? ${archived}`;
}

/** Remove from inventory: a deleted sandbox, then a stale entry, then a stopped sandbox. */
function removeConfirmation(
  sandbox: AdminSandbox,
  deletionComplete: boolean,
  staleInventoryEntry: boolean,
): string {
  return deletionComplete
    ? `Remove this deleted sandbox from the admin inventory? ${deletedRemains(sandbox)}`
    : staleInventoryEntry
      ? `Remove the stale sandbox entry shared by ${sessionCount(sandbox.member_count)} from the admin inventory? ` +
        'No container or file is deleted, and nothing is archived to S3. ' +
        'The entry returns when the host reports the sandbox running or new work resumes.'
      : `Remove the stopped sandbox shared by ${sessionCount(sandbox.member_count)} from the admin inventory? ` +
        'Workspace files, native sessions and chat history are kept. ' +
        'The entry returns when one of its sessions resumes.';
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
  if (kind === 'recover')
    return (
      'The server first checks that S3 still has the checkpoint. The next message to ' +
      `${sandbox.member_count === 1 ? 'its session' : `one of its ${sessionCount(sandbox.member_count)}`} ` +
      'then restores the sandbox. Messages that already failed are not sent again.'
    );
  if (kind === 'archive') return removeConfirmation(sandbox, deletionComplete, staleInventoryEntry);
  return null;
}
