'use client';

import { useState } from 'react';

import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import { useAccountNames } from '../../accountNames';
import { CARD, DANGER_BUTTON } from '../../shared';
import { TypedConfirmation } from '../../TypedConfirmation';
import {
  DISCARD_PROMPT,
  DISCARD_WARNING,
  discardPhrase,
  discardSummary,
  sandboxActionButton,
} from '../actionLabels';
import { discardDescription } from '../sandboxActions';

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
 * the browser's confirmation. Delete without archive loses the files for good,
 * so it opens a typed confirmation first, whose red button then asks the same
 * browser confirmation as before. The panel closes once the request is sent; a
 * declined browser confirmation sends nothing and keeps the typed phrase.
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
  const discardHeld = discardBlocked !== null || deletionRetryExhausted;
  return (
    <section className={`${CARD} mt-6 p-5`} aria-labelledby="sandbox-delete-heading">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="max-w-2xl">
          <h3
            id="sandbox-delete-heading"
            className="text-sm font-semibold text-gray-900 dark:text-gray-100"
          >
            Archive and delete sandbox
          </h3>
          <p className="mt-1 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
            Uploads and verifies workspace files and native session history in S3 before deleting
            the retained container. Live native resume will no longer be available. A sandbox still
            recorded as running is deleted only after the host proves that exact container is
            already stopped or dead, and idle.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={deleting || deleteBlocked !== null}
            onClick={() => void onDelete(false)}
            className={DANGER_BUTTON}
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
            {sandbox.deletion_state === 'pending' && sandbox.deletion_discard
              ? 'Deleting without archive…'
              : 'Delete without archive'}
          </button>
        </div>
      </div>
      <p className="mt-3 text-xs leading-relaxed text-gray-500 dark:text-gray-400">
        {discardDescription(
          sandbox,
          'Delete without archive destroys the host copy. It does not upload workspace files or native session history.',
        )}
      </p>
      {deleteBlocked && (
        <p className="mt-3 text-xs text-gray-500 dark:text-gray-400">{deleteBlocked}</p>
      )}
      {typing && (
        <div className="mt-4">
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
    </section>
  );
}
