import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import { Notice } from '../../console';
import { isDeletionPending } from '../sandboxActions';
import { number, Time } from '../../shared';

const NOTE = 'max-w-4xl text-sm leading-5';

/**
 * Where a deletion stands, under the page head: finished, in progress, failed
 * or waiting to retry, and the receipt of the S3 archive once there is one.
 */
export function DeletionNotices({ sandbox }: { sandbox: AdminSandbox }) {
  const state = sandbox.deletion_state ?? 'none';
  return (
    <>
      {state === 'deleted' && (
        <div role="status" className={`${NOTE} text-foreground`}>
          Sandbox deleted
          {sandbox.deleted_at && (
            <>
              {' '}
              <Time value={sandbox.deleted_at} />
            </>
          )}
          .{' '}
          {sandbox.deletion_discard
            ? 'It had no S3 archive, so its workspace files and native session history are gone.'
            : 'Its workspace files and native session history are archived in S3.'}
        </div>
      )}

      {state === 'pending' && (
        <div role="status" className={`${NOTE} text-status-warning`}>
          {sandbox.deletion_requested_at && (
            <>
              Deletion requested <Time value={sandbox.deletion_requested_at} />.{' '}
            </>
          )}
          {sandbox.deletion_discard
            ? 'Deleting the container without an S3 archive.'
            : 'Archiving to S3. The container is deleted once the upload is verified.'}
        </div>
      )}

      {state === 'archived' && (
        <div role="status" className={`${NOTE} text-status-warning`}>
          Archive verified in S3. Waiting for the host to delete the container.
        </div>
      )}

      {state === 'failed' && (
        <Notice error>
          Deletion failed:{' '}
          {sandbox.deletion_error ?? 'The archive could not be verified. Confirm again to retry.'}
        </Notice>
      )}
      {isDeletionPending(sandbox) && sandbox.deletion_error && (
        <Notice error>Deletion is waiting to retry: {sandbox.deletion_error}</Notice>
      )}
      {sandbox.deletion_archive_key && <DeletionReceipt sandbox={sandbox} />}
    </>
  );
}

function DeletionReceipt({ sandbox }: { sandbox: AdminSandbox }) {
  return (
    <div className="break-all text-xs leading-5 text-secondary">
      <p>
        S3 archive: <code className="text-foreground">{sandbox.deletion_archive_key}</code>
      </p>
      {sandbox.deletion_sha256 && (
        <p>
          SHA-256: <code className="text-foreground">{sandbox.deletion_sha256}</code>
        </p>
      )}
      {sandbox.deletion_size_bytes != null && (
        <p>Archive size: {number(sandbox.deletion_size_bytes)} bytes</p>
      )}
    </div>
  );
}
