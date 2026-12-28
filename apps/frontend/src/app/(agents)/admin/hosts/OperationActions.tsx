'use client';

import { useConfirm } from '@/components/ui/useConfirm';
import {
  actOnComputeOperation,
  cancelMoveAndDeleteCopy,
  type ComputeOperation,
  type LastCopyReason,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { Notice } from '../console';
import { buttonClass } from './compute-ui';

const WHY_LAST: Record<LastCopyReason, string> = {
  source_ended_copy_kept: 'The old server has ended.',
  source_silent_copy_kept: 'The old server did not answer, or no longer lists every sandbox.',
};

/**
 * Retry or cancel an operation. A cancel that may delete the last copy of a Host's files asks
 * first, and tells the server which reason was read: the move may have stopped for another since.
 */
export default function OperationActions({
  operation,
  onOperation,
  onRefused,
}: {
  operation: ComputeOperation;
  onOperation: (operation: ComputeOperation) => void;
  /** Read the operation again: it may no longer be what this page shows. */
  onRefused: () => void;
}) {
  const { busy, error, run } = useAction<'ask'>();
  const { confirm, confirmation } = useConfirm({ cancelLabel: 'Keep the copy', lang: 'en' });

  const act = (send: () => Promise<{ operation: ComputeOperation }>, key?: 'ask') =>
    run(async () => {
      try {
        onOperation((await send()).operation);
      } catch (cause) {
        onRefused();
        throw cause;
      }
    }, key);

  async function cancel() {
    const { id, cancel_acknowledgement: reason } = operation;
    // The server first asks the old one for its files, for up to a minute.
    const key = operation.kind === 'rotate' ? 'ask' : undefined;
    if (!reason) return act(() => actOnComputeOperation(id, 'cancel'), key);
    const agreed = await confirm({
      title: 'Cancel the move and delete the copy?',
      danger: true,
      confirmLabel: 'Cancel move and delete copy',
      children: (
        <>
          <p>
            {WHY_LAST[reason]} The replacement may hold the last copy of the Host’s files.
            Cancelling the move releases the replacement and deletes that copy.
          </p>
          <p>The files cannot be recovered. Take what you need from the replacement first.</p>
        </>
      ),
    });
    return agreed && act(() => cancelMoveAndDeleteCopy(id, reason));
  }

  const allows = (action: ComputeOperation['allowed_actions'][number]) =>
    operation.allowed_actions.includes(action);
  return (
    <>
      <div className="mt-4 flex flex-wrap gap-2">
        {allows('retry') && (
          <button
            type="button"
            className={`${buttonClass} ui-button-held`}
            aria-disabled={busy !== false}
            onClick={() => void act(() => actOnComputeOperation(operation.id, 'retry'))}
          >
            Retry operation
          </button>
        )}
        {allows('cancel') && (
          <button
            type="button"
            className={`${buttonClass} ui-button-held`}
            aria-disabled={busy !== false}
            onClick={() => {
              if (!busy) void cancel();
            }}
          >
            {busy === 'ask' ? 'Checking the old server…' : 'Cancel operation'}
          </button>
        )}
      </div>
      <Notice error className="my-3">
        {error}
      </Notice>
      {confirmation}
    </>
  );
}
