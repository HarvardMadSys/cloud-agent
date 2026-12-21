import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import { BUTTON } from '../shared';

import { discardHint, type SandboxAction, type sandboxActionState } from './sandboxActions';
import { deletedRemains } from './sandboxConfirmations';

/** What each control reads: the reviewed sandbox, its rules, and the action in flight. */
interface ControlProps {
  sandbox: AdminSandbox;
  actionState: ReturnType<typeof sandboxActionState>;
  pendingAction: SandboxAction | null;
  busy: boolean;
  loading: boolean;
  onAction: (kind: SandboxAction) => Promise<void>;
}

/**
 * The four sandbox controls, each with the reason it is blocked or what it does.
 * A reason that blocks every control is shown once, above them.
 */
export function SandboxControls(props: ControlProps) {
  const { controlsBlocked } = props.actionState;
  return (
    <>
      {controlsBlocked && (
        <p className="mt-3 text-xs text-gray-500 dark:text-gray-400">{controlsBlocked}</p>
      )}
      <StopControl {...props} />
      <InventoryControl {...props} />
      <DeleteControl {...props} />
      <DiscardControl {...props} />
    </>
  );
}

/** Stop idle sandbox, which stops the container for every member session. */
function StopControl({
  sandbox,
  actionState,
  pendingAction,
  busy,
  loading,
  onAction,
}: ControlProps) {
  const { stopBlocked, controlsBlocked } = actionState;
  return (
    <div className="mt-4 flex flex-wrap items-center gap-3">
      <button
        type="button"
        className={BUTTON}
        disabled={busy || loading || stopBlocked !== null}
        onClick={() => void onAction('stop')}
      >
        {pendingAction === 'stop' ? 'Requesting stop…' : 'Stop idle sandbox'}
      </button>
      {!controlsBlocked && (
        <p className="text-xs text-gray-500 dark:text-gray-400">
          {stopBlocked ??
            `Affects ${sandbox.member_count === 1 ? 'its 1 member session' : `all ${sandbox.member_count} member sessions`}. The server checks that the sandbox is still idle.`}
        </p>
      )}
    </div>
  );
}

/** Remove from inventory, or Restore to inventory once the sandbox is removed. */
function InventoryControl({
  sandbox,
  actionState,
  pendingAction,
  busy,
  loading,
  onAction,
}: ControlProps) {
  const { inventoryBlocked, controlsBlocked, staleInventoryEntry, deletionComplete } = actionState;
  return (
    <div className="mt-3 flex flex-wrap items-center gap-3">
      <button
        type="button"
        className={BUTTON}
        disabled={busy || loading || inventoryBlocked !== null}
        onClick={() => void onAction(sandbox.archived_at ? 'restore' : 'archive')}
      >
        {pendingAction === 'archive'
          ? 'Removing…'
          : pendingAction === 'restore'
            ? 'Restoring…'
            : sandbox.archived_at
              ? 'Restore to inventory'
              : staleInventoryEntry
                ? 'Remove stale entry'
                : 'Remove from inventory'}
      </button>
      {!controlsBlocked && (
        <p className="text-xs text-gray-500 dark:text-gray-400">
          {inventoryBlocked ??
            (sandbox.archived_at
              ? 'Makes this sandbox visible in the admin inventory again.'
              : deletionComplete
                ? `Hides this deleted sandbox. ${deletedRemains(sandbox)}`
                : staleInventoryEntry
                  ? 'Removes only the offline host’s inventory entry. Retained containers and files are not deleted; chat history and recorded native state remain. If the host reports it running or new work resumes, the entry returns.'
                  : 'Hides this stopped sandbox. Workspace files, native sessions, and chat history are retained.')}
        </p>
      )}
    </div>
  );
}

/**
 * Archive to S3 and delete. Its hint is left out when it would repeat the stop
 * control's reason, unless the sandbox can be force deleted.
 */
function DeleteControl({ actionState, pendingAction, busy, loading, onAction }: ControlProps) {
  const { stopBlocked, deleteBlocked, controlsBlocked, forceDelete, deletionRetryExhausted } =
    actionState;
  return (
    <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-gray-200 pt-4 dark:border-white/10">
      <button
        type="button"
        className={`${BUTTON} text-red-700 dark:text-red-400`}
        disabled={busy || loading || deleteBlocked !== null}
        onClick={() => void onAction('delete')}
      >
        {pendingAction === 'delete'
          ? forceDelete
            ? 'Verifying stopped state…'
            : 'Requesting deletion…'
          : deletionRetryExhausted
            ? 'Resume deletion'
            : forceDelete
              ? 'Verify stopped and force delete'
              : 'Archive to S3 and delete'}
      </button>
      {!controlsBlocked && (forceDelete || deleteBlocked !== stopBlocked) && (
        <p className="text-xs text-gray-500 dark:text-gray-400">
          {deleteBlocked ??
            (forceDelete
              ? 'Asks the server to verify that this exact container is already stopped or dead, and idle. It will not stop a running container, and S3 archival is still required before deletion.'
              : 'Uploads and verifies files and native session history in S3 before deleting the retained container. Live native resume will no longer be available.')}
        </p>
      )}
    </div>
  );
}

/** Delete without archive, which stays disabled while a deletion's retries are stopped. */
function DiscardControl({
  sandbox,
  actionState,
  pendingAction,
  busy,
  loading,
  onAction,
}: ControlProps) {
  const { deleteBlocked, discardBlocked, controlsBlocked, deletionRetryExhausted } = actionState;
  const discardText = discardHint(sandbox, deleteBlocked, discardBlocked);
  return (
    <div className="mt-3 flex flex-wrap items-center gap-3">
      <button
        type="button"
        className={`${BUTTON} text-red-700 dark:text-red-400`}
        disabled={busy || loading || discardBlocked !== null || deletionRetryExhausted}
        onClick={() => void onAction('discard')}
      >
        {pendingAction === 'discard' ? 'Requesting deletion…' : 'Delete without archive'}
      </button>
      {!controlsBlocked && discardText !== null && (
        <p className="text-xs text-gray-500 dark:text-gray-400">{discardText}</p>
      )}
    </div>
  );
}
