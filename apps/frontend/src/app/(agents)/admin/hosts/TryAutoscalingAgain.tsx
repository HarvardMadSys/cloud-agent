'use client';

import toast from 'react-hot-toast';

import { Button } from '@/components/ui/Button';
import { retryAutoscaling, type CloudLabAutoscalingSnapshot } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';
import { getErrorMessage } from '@/lib/utils/errors';

import { Notice } from '../console';
import { stoppedByFailures } from './autoscalingWords';

/** Lets the pool add servers again once several in a row have failed, which stops it. */
export function TryAutoscalingAgain({
  pool,
  onPool,
  onAnswered,
}: {
  pool: CloudLabAutoscalingSnapshot;
  onPool: (pool: CloudLabAutoscalingSnapshot) => void;
  /** Read the pool again: a read from before may still answer, and a refusal says it changed. */
  onAnswered: () => void;
}) {
  const { busy, error, run } = useAction(
    (cause) => `Could not start auto-scaling again. ${getErrorMessage(cause)}`,
  );
  const start = () =>
    run(async () => {
      try {
        onPool(await retryAutoscaling());
        toast.success('Auto-scaling adds servers again');
      } finally {
        onAnswered();
      }
    });
  return (
    <>
      {stoppedByFailures(pool) && (
        <Button size="sm" className="mt-3" busy={busy !== false} onClick={() => void start()}>
          Try again
        </Button>
      )}
      <Notice error className="mt-2">
        {error}
      </Notice>
    </>
  );
}
