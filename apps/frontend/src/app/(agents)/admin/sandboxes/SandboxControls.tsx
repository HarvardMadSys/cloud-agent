import { useState } from 'react';

import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import { useAccountNames } from '../accountNames';
import { BUTTON, DANGER_BUTTON } from '../shared';
import { TypedConfirmation } from '../TypedConfirmation';

import {
  DISCARD_PROMPT,
  DISCARD_WARNING,
  discardPhrase,
  discardSummary,
  sandboxActionButton,
} from './actionLabels';
import {
  givesUpArchive,
  isRecoverable,
  type SandboxAction,
  type sandboxActionState,
} from './sandboxActions';

/** What each control reads: the reviewed sandbox, its rules, and the action in flight. */
interface ControlProps {
  sandbox: AdminSandbox;
  actionState: ReturnType<typeof sandboxActionState>;
  pendingAction: SandboxAction | null;
  busy: boolean;
  loading: boolean;
  /** Resolves true once a request went out, false when nothing was sent. */
  onAction: (kind: SandboxAction) => Promise<boolean>;
}

/**
 * The sandbox controls, each with the reason it is blocked or what it does.
 * A reason that blocks every control is shown once, above them.
 */
export function SandboxControls(props: ControlProps) {
  const { controlsBlocked } = props.actionState;
  return (
    <>
      {controlsBlocked && <p className="text-xs text-secondary">{controlsBlocked}</p>}
      {isRecoverable(props.sandbox) && <RecoverControl {...props} />}
      <StopControl {...props} />
      <InventoryControl {...props} />
      <DeleteControl {...props} />
      <DiscardControl {...props} />
    </>
  );
}

/** Restore from checkpoint, shown only for a lost sandbox that still has one. */
function RecoverControl({ actionState, pendingAction, busy, loading, onAction }: ControlProps) {
  return (
    <div className="flex flex-wrap items-center gap-3 border-t border-border/60 pt-3">
      <button
        type="button"
        className={`${BUTTON} ui-button-held`}
        disabled={actionState.controlsBlocked !== null}
        aria-disabled={busy || loading}
        onClick={() => void onAction('recover')}
      >
        {pendingAction === 'recover' ? 'Checking the checkpoint…' : 'Restore from checkpoint'}
      </button>
    </div>
  );
}

/** Stop idle sandbox, which stops the container for every member session. */
function StopControl({ actionState, pendingAction, busy, loading, onAction }: ControlProps) {
  const { stopBlocked, controlsBlocked } = actionState;
  return (
    <div className="flex flex-wrap items-center gap-3 border-t border-border/60 pt-3">
      <button
        type="button"
        className={`${BUTTON} ui-button-held`}
        disabled={stopBlocked !== null}
        aria-disabled={busy || loading}
        onClick={() => void onAction('stop')}
      >
        {pendingAction === 'stop' ? 'Requesting stop…' : 'Stop idle sandbox'}
      </button>
      {!controlsBlocked && stopBlocked && <p className="text-xs text-secondary">{stopBlocked}</p>}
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
  const { inventoryBlocked, controlsBlocked, staleInventoryEntry } = actionState;
  return (
    <div className="flex flex-wrap items-center gap-3">
      <button
        type="button"
        className={`${BUTTON} ui-button-held`}
        disabled={inventoryBlocked !== null}
        aria-disabled={busy || loading}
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
      {!controlsBlocked && inventoryBlocked && (
        <p className="text-xs text-secondary">{inventoryBlocked}</p>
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
    <div className="flex flex-wrap items-center gap-3 border-t border-border/60 pt-3">
      <button
        type="button"
        className={`${DANGER_BUTTON} ui-button-held`}
        disabled={deleteBlocked !== null}
        aria-disabled={busy || loading}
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
      {!controlsBlocked && deleteBlocked && (forceDelete || deleteBlocked !== stopBlocked) && (
        <p className="text-xs text-secondary">{deleteBlocked}</p>
      )}
    </div>
  );
}

/**
 * Delete without archive, which stays disabled while a deletion's retries are
 * stopped. The files are lost for good, so it opens a typed confirmation; its
 * red button then asks the confirmation with the full consequences.
 * The panel closes once the request is sent. A declined confirmation
 * or a review too old to act on sends nothing, so the panel and the typed
 * phrase stay for another try.
 */
function DiscardControl({
  sandbox,
  actionState,
  pendingAction,
  busy,
  loading,
  onAction,
}: ControlProps) {
  const { deleteBlocked, discardBlocked, controlsBlocked, deletionRetryExhausted } = actionState;
  const [typing, setTyping] = useState(false);
  const nameOf = useAccountNames([sandbox.user_id]);
  const discardText = discardBlocked === deleteBlocked ? null : discardBlocked;
  const blocked = discardBlocked !== null || (deletionRetryExhausted && !givesUpArchive(sandbox));
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <button
          type="button"
          className={`${DANGER_BUTTON} ui-button-held`}
          aria-expanded={typing}
          disabled={blocked}
          aria-disabled={busy || loading}
          onClick={() => {
            if (!busy && !loading) setTyping(true);
          }}
        >
          {pendingAction === 'discard' ? 'Requesting deletion…' : 'Delete without archive'}
        </button>
        {!controlsBlocked && discardText !== null && (
          <p className="text-xs text-secondary">{discardText}</p>
        )}
      </div>
      {typing && (
        <TypedConfirmation
          label="Delete without archive"
          consequence={discardSummary(1)}
          warning={DISCARD_WARNING}
          prompt={DISCARD_PROMPT}
          phrase={discardPhrase(1)}
          confirm={sandboxActionButton('discard', 1, [nameOf(sandbox.user_id) ?? sandbox.user_id])}
          cancel="Cancel"
          busy={busy}
          // A detail read keeps the field: only the button waits for it.
          blocked={blocked || loading}
          autoFocus
          onConfirm={() =>
            void onAction('discard').then((sent) => {
              if (sent) setTyping(false);
            })
          }
          onCancel={() => setTyping(false)}
        />
      )}
    </div>
  );
}
