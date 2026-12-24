'use client';

import { useState } from 'react';

import type { AdminSandbox } from '@/lib/api/adminSandboxes';
import { Section } from '@/components/ui/Section';

import { useAccountNames } from '../../accountNames';
import { FINE_PRINT } from '../../console';
import { DANGER_BUTTON } from '../../shared';
import { TypedConfirmation } from '../../TypedConfirmation';
import {
  DISCARD_PROMPT,
  DISCARD_WARNING,
  discardPhrase,
  discardSummary,
  sandboxActionButton,
} from '../actionLabels';
import { givesUpArchive, isDeletionPending } from '../sandboxActions';

/** What the archive-and-delete button says for the sandbox's deletion state. */
function deleteLabel(
  sandbox: AdminSandbox,
  { deleting, forceDelete, deletionComplete, deletionRetryExhausted }: DeletionFlags,
): string {
  const state = sandbox.deletion_state;
  if (deleting) return forceDelete ? 'Verifying stopped state…' : 'Requesting deletion…';
  if (deletionComplete) return 'Sandbox deleted';
  if (deletionRetryExhausted) return 'Resume deletion';
  if (state === 'pending')
    return sandbox.deletion_discard ? 'Deletion in progress' : 'Archiving to S3…';
  if (state === 'archived') return 'Deleting archived sandbox…';
  if (state === 'failed') return 'Retry archive and delete';
  return forceDelete ? 'Verify stopped and force delete' : 'Archive to S3 and delete';
}

interface DeletionFlags {
  deleting: boolean;
  forceDelete: boolean;
  deletionComplete: boolean;
  deletionRetryExhausted: boolean;
}

/**
 * The detail page's two deletions. Archive to S3 and delete goes straight to
 * the confirmation. Delete without archive loses the files for good, so it opens
 * a typed confirmation first, whose red button then asks the same confirmation.
 * The panel closes once the request is sent; a declined confirmation sends
 * nothing and keeps the typed phrase.
 */
export function DeleteSandboxSection({
  sandbox,
  deleteBlocked,
  discardBlocked,
  onDelete,
  ...flags
}: DeletionFlags & {
  sandbox: AdminSandbox;
  deleteBlocked: string | null;
  discardBlocked: string | null;
  /** Resolves true once a request went out, false when nothing was sent. */
  onDelete: (discard?: boolean) => Promise<boolean>;
}) {
  const [typing, setTyping] = useState(false);
  const nameOf = useAccountNames([sandbox.user_id]);
  const { deleting, deletionRetryExhausted } = flags;
  const discardHeld =
    discardBlocked !== null || (deletionRetryExhausted && !givesUpArchive(sandbox));
  return (
    <Section
      id="sandbox-delete-heading"
      title="Archive and delete sandbox"
      about="Archiving uploads the workspace files and native session history to S3 and verifies them before the container is deleted. Without an archive they are lost. Either way, live native resume ends."
    >
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          disabled={deleteBlocked !== null}
          aria-disabled={deleting}
          onClick={() => void onDelete(false)}
          className={`${DANGER_BUTTON} ui-button-held`}
        >
          {deleteLabel(sandbox, flags)}
        </button>
        <button
          type="button"
          aria-expanded={typing}
          disabled={deleting || discardHeld}
          onClick={() => setTyping(true)}
          className={DANGER_BUTTON}
        >
          {isDeletionPending(sandbox) && sandbox.deletion_discard
            ? 'Deleting without archive…'
            : 'Delete without archive'}
        </button>
      </div>
      {deleteBlocked && <p className={`mt-2 max-w-3xl ${FINE_PRINT}`}>{deleteBlocked}</p>}
      {typing && (
        <div className="mt-4 max-w-3xl">
          <TypedConfirmation
            label="Delete without archive"
            consequence={discardSummary(1)}
            warning={DISCARD_WARNING}
            prompt={DISCARD_PROMPT}
            phrase={discardPhrase(1)}
            confirm={sandboxActionButton('discard', 1, [
              nameOf(sandbox.user_id) ?? sandbox.user_id,
            ])}
            cancel="Cancel"
            busy={deleting}
            blocked={discardHeld}
            autoFocus
            onConfirm={() =>
              void onDelete(true).then((sent) => {
                if (sent) setTyping(false);
              })
            }
            onCancel={() => setTyping(false)}
          />
        </div>
      )}
    </Section>
  );
}
