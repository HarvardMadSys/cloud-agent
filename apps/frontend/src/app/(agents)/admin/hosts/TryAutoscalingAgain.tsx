'use client';

import type { RefObject } from 'react';
import toast from 'react-hot-toast';

import { Button } from '@/components/ui/Button';
import { retryAutoscaling, type CloudLabAutoscalingSnapshot } from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';
import { useMountedRef } from '@/lib/useMountedRef';
import { getErrorMessage } from '@/lib/utils/errors';

import { Notice } from '../console';
import { answeredNow, type PoolAnswer } from '../reads/servers';
import { stoppedByFailures } from './autoscalingWords';

interface Answers {
  onPool: (pool: PoolAnswer) => void;
  /** Read the pool again: a read from before may still answer, and a refusal says it changed. */
  onAnswered: () => void;
}

/** Lets the pool add servers again once several in a row have failed, which stops it. */
export function TryAutoscalingAgain({
  pool,
  ...answers
}: Answers & { pool: CloudLabAutoscalingSnapshot }) {
  const open = useMountedRef();
  // Why it could not is about this stop, and goes with it.
  return stoppedByFailures(pool) ? <TryAgain {...answers} open={open} /> : null;
}

const refusal = (cause: unknown) => `Could not start auto-scaling again. ${getErrorMessage(cause)}`;

function TryAgain({ onPool, onAnswered, open }: Answers & { open: Readonly<RefObject<boolean>> }) {
  const { busy, error, run } = useAction(refusal);
  const start = () =>
    run(async () => {
      try {
        onPool(answeredNow(await retryAutoscaling()));
        toast.success('Auto-scaling can add servers again');
      } catch (cause) {
        if (!open.current) toast.error(refusal(cause));
        throw cause;
      } finally {
        onAnswered();
      }
    });
  return (
    <>
      <Button size="sm" className="mt-3" busy={busy !== false} onClick={() => void start()}>
        Try again
      </Button>
      <Notice error className="mt-2">
        {error}
      </Notice>
    </>
  );
}
