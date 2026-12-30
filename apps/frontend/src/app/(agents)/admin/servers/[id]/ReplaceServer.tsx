'use client';

import { Button } from '@/components/ui/Button';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import { Fact, Facts } from '@/components/ui/Facts';
import type { ComputeAllocation } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

/** What moving a server to another node does, and the node types it tries. */
export function ReplaceServer({
  allocation: { name, policy },
  onReplace,
  onClose,
}: {
  allocation: ComputeAllocation;
  /** Starts the replacement, and fails with why it did not start. */
  onReplace: () => Promise<void>;
  onClose: () => void;
}) {
  const { busy, error, run } = useAction();
  const sending = busy !== false;
  return (
    <DialogFrame
      size="md"
      lang="en"
      title={`Replace ${name}`}
      closeLabel="Close"
      busy={sending}
      onClose={onClose}
      bodyDescribes
      footer={
        <>
          <Button onClick={onClose} held={sending}>
            Cancel
          </Button>
          <Button look="primary" busy={sending} onClick={() => void run(onReplace)}>
            Start replacement
          </Button>
        </>
      }
    >
      <p className="text-sm leading-6 text-secondary">
        Moves every task and sandbox to a new node of the first available type, then releases this
        one. New turns wait until the server has moved.
      </p>
      <Facts look="plain" className="mt-4">
        <Fact label="Node types, in order">{policy.node_types.join(', ')}</Fact>
      </Facts>
      {error ? (
        <ErrorText role="alert" className="mt-4 text-sm">
          {error}
        </ErrorText>
      ) : null}
    </DialogFrame>
  );
}
