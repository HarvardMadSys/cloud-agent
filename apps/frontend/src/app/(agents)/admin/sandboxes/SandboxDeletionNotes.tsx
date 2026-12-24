import type { AdminSandbox, AdminSandboxDetail } from '@/lib/api/adminSandboxes';
import { SECTION_HEADING } from '@/components/ui/Section';

import { Notice } from '../console';
import { number, Time } from '../shared';

/**
 * Where a deletion stands: in progress, finished, out of automatic retries,
 * failed, or waiting to retry after an error; and the receipt of its S3 archive.
 */
export function SandboxDeletionNotes({
  sandbox,
  deletionComplete,
}: {
  sandbox: AdminSandbox;
  deletionComplete: boolean;
}) {
  const retryError =
    sandbox.deletion_state !== 'failed' && !sandbox.deletion_retry_exhausted_at
      ? sandbox.deletion_error
      : null;
  return (
    <>
      {sandbox.deletion_state === 'pending' && !sandbox.deletion_retry_exhausted_at && (
        <Notice warning>
          {sandbox.deletion_discard
            ? 'Deleting the container without an S3 archive.'
            : 'Archiving to S3. The container is deleted once the upload is verified.'}
        </Notice>
      )}
      {sandbox.deletion_state === 'archived' && !sandbox.deletion_retry_exhausted_at && (
        <Notice warning>
          Archive verified in S3. Waiting for the host to delete the container.
        </Notice>
      )}
      {deletionComplete && (
        <Notice>
          {sandbox.deletion_discard
            ? 'Sandbox deleted without an S3 archive. Its workspace files and native session history are gone.'
            : 'Sandbox deleted. Its workspace files and native session history are archived in S3.'}
          {sandbox.deleted_at && (
            <>
              {' '}
              Deleted <Time value={sandbox.deleted_at} />.
            </>
          )}
        </Notice>
      )}
      {sandbox.deletion_retry_exhausted_at && (
        <Notice error>
          Automatic deletion retries stopped. Resume deletion to continue the same request.
        </Notice>
      )}
      {sandbox.deletion_state === 'failed' && (
        <Notice error>
          Deletion failed:{' '}
          {sandbox.deletion_error ?? 'The host could not complete the archive and deletion.'}
        </Notice>
      )}
      {retryError && <Notice error>Deletion is waiting to retry: {retryError}</Notice>}
      <DeletionArchiveReceipt sandbox={sandbox} />
    </>
  );
}

/** The S3 archive a deletion uploaded, if any: its key, and its checksum and size when known. */
function DeletionArchiveReceipt({ sandbox }: { sandbox: AdminSandbox }) {
  if (!sandbox.deletion_archive_key) return null;
  return (
    <div className="break-all text-xs leading-5 text-secondary">
      <p>
        S3 archive: <code>{sandbox.deletion_archive_key}</code>
      </p>
      {sandbox.deletion_sha256 && (
        <p>
          SHA-256: <code>{sandbox.deletion_sha256}</code>
        </p>
      )}
      {sandbox.deletion_size_bytes != null && (
        <p>Archive size: {number(sandbox.deletion_size_bytes)} bytes</p>
      )}
    </div>
  );
}

/** Each attempt the control plane made at a deletion, for diagnosis. */
export function DeletionAttempts({
  attempts,
}: {
  attempts: AdminSandboxDetail['deletion_attempts'];
}) {
  return (
    <section aria-label="Deletion attempts">
      <h3 className={`border-b border-border pb-2 ${SECTION_HEADING}`}>Deletion attempts</h3>
      {attempts.map((attempt) => (
        <article
          key={attempt.correlation_id}
          className="border-b border-border/60 py-2.5 text-xs leading-5 text-secondary last:border-b-0"
        >
          <p>
            Attempt {attempt.attempt_number} · {attempt.outcome.replaceAll('_', ' ')} ·{' '}
            {attempt.stage.replaceAll('_', ' ')} · <Time value={attempt.started_at} />
          </p>
          <p>
            Correlation: <code>{attempt.correlation_id}</code>
          </p>
          {(attempt.failure_code || attempt.sandbox_manager_status != null) && (
            <p>
              {attempt.failure_code && (
                <>
                  Failure: <code>{attempt.failure_code}</code>
                </>
              )}
              {attempt.failure_code && attempt.sandbox_manager_status != null && ' · '}
              {attempt.sandbox_manager_status != null &&
                `Sandbox manager HTTP ${attempt.sandbox_manager_status}`}
            </p>
          )}
          <p>
            Retry class: {attempt.retry_class ?? 'none'} · Retry scheduled:{' '}
            {attempt.retry_scheduled == null ? 'unknown' : attempt.retry_scheduled ? 'yes' : 'no'}
            {' · '}Cleanup: {attempt.cleanup_outcome.replaceAll('_', ' ')}
          </p>
        </article>
      ))}
    </section>
  );
}
