import type { AdminSandbox } from '@/lib/api/adminSandboxes';

import { Time } from '../shared';

import { deletedRemains } from './sandboxConfirmations';

/**
 * The sandbox's state when the details were read, what that state means, and
 * whether it is removed from the admin inventory.
 */
export function SandboxStateNotes({
  sandbox,
  observedAt,
  deletionComplete,
}: {
  sandbox: AdminSandbox;
  observedAt: string;
  deletionComplete: boolean;
}) {
  return (
    <>
      <p className="mt-3 text-xs text-gray-500 dark:text-gray-400">
        State:{' '}
        <strong className="font-medium text-gray-900 dark:text-gray-100">
          {sandbox.state.replaceAll('_', ' ')}
        </strong>
        {' · '}Reviewed <Time value={observedAt} />
      </p>
      {sandbox.state === 'stopping' && (
        <p role="status" className="mt-2 text-sm text-amber-700 dark:text-amber-400">
          {sandbox.stop_requested_at ? 'Stop requested.' : 'Container is stopping.'} Waiting for the
          host to confirm that the container has stopped.
        </p>
      )}
      {sandbox.state === 'stopped' && (
        <p role="status" className="mt-2 text-sm text-gray-700 dark:text-gray-200">
          The host reports this sandbox as stopped.
        </p>
      )}
      {sandbox.state === 'cold' && (
        <p role="status" className="mt-2 text-sm text-gray-700 dark:text-gray-200">
          Its host was removed. Only the latest checkpoint holds this sandbox; the next message to
          any of its chats restores it on another host.
        </p>
      )}
      {sandbox.state === 'restoring' && (
        <p role="status" className="mt-2 text-sm text-amber-700 dark:text-amber-400">
          {sandbox.host} is recreating this sandbox from its checkpoint.
        </p>
      )}
      {sandbox.archived_at && (
        <p role="status" className="mt-2 text-sm text-gray-700 dark:text-gray-200">
          Removed from the admin inventory.{' '}
          {deletionComplete
            ? deletedRemains(sandbox)
            : sandbox.state !== 'stopped'
              ? 'Any retained container and workspace files are unchanged. Chat history and recorded native state remain.'
              : 'Workspace files, native sessions, and chat history are retained.'}
        </p>
      )}
    </>
  );
}
