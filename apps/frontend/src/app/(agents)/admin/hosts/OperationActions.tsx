'use client';

import { Button } from '@/components/ui/Button';
import { useConfirm } from '@/components/ui/useConfirm';
import {
  actOnComputeOperation,
  cancelMoveAndDeleteCopy,
  type ComputeOperation,
  type LastCopyReason,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { Notice } from '../console';

const WHY_LAST: Record<LastCopyReason, string> = {
  source_ended_copy_kept: 'The old server has ended.',
  source_silent_copy_kept: 'The old server did not answer, or no longer lists every sandbox.',
};

/**
 * Try again or cancel an operation. A cancel that may delete the last copy of a Host's files asks
 * first, and tells the server which reason was read: the move may have stopped for another since.
 */
export default function OperationActions({
  operation,
  titleId,
  server,
  onOperation,
  onRefused,
}: {
  operation: ComputeOperation;
  /** The element that names it. */
  titleId: string;
  /** The name of its server, where that has a record. */
  server?: string;
  onOperation: (operation: ComputeOperation) => void;
  /** Read the operation again: it may no longer be what this page shows. */
  onRefused: () => void;
}) {
  const { busy, error, run } = useAction<'retry' | 'cancel'>();
  const { confirm, confirmation } = useConfirm({ cancelLabel: 'Keep the copy', lang: 'en' });

  const act = (
    send: () => Promise<{ operation: ComputeOperation }>,
    key: 'retry' | 'cancel' = 'cancel',
  ) =>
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
    if (!reason) return act(() => actOnComputeOperation(id, 'cancel'));
    const agreed = await confirm({
      title: `Cancel the move${server ? ` of ${server}` : ''} and delete the copy?`,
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
  if (!allows('retry') && !allows('cancel') && !error) return confirmation;
  return (
    <>
      <div className="mt-2 flex flex-wrap gap-2">
        {allows('retry') && (
          <Button
            size="sm"
            aria-describedby={titleId}
            busy={busy === 'retry'}
            held={busy === 'cancel'}
            onClick={() => void act(() => actOnComputeOperation(operation.id, 'retry'), 'retry')}
          >
            Try again
          </Button>
        )}
        {allows('cancel') && (
          <Button
            size="sm"
            aria-describedby={titleId}
            busy={busy === 'cancel'}
            held={busy === 'retry'}
            onClick={() => void cancel()}
          >
            {/* The old server is asked for its files first, for up to a minute. */}
            {busy === 'cancel' && operation.kind === 'rotate'
              ? 'Checking the old server…'
              : 'Cancel'}
          </Button>
        )}
      </div>
      <Notice error className="mt-2">
        {error}
      </Notice>
      {confirmation}
    </>
  );
}
