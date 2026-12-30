import { useState } from 'react';
import toast from 'react-hot-toast';

import { dateTime } from '@/components/features/admin/dates';
import { amountInWords } from '@/lib/amounts';
import {
  extendComputeAllocation,
  type ComputeAllocation,
  type ComputeOperation,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { hasStopped, isInProgress } from '../../hosts/operationWords';
import { operationOf } from '../../hosts/useComputeIntent';
import {
  addsTo,
  grantedEnd,
  hasMovedOn,
  mayHaveArrived,
  newExtension,
  recentRequest,
  targetOf,
  time,
  type Extension,
  type LostRequest,
} from './extension';

/**
 * What the reader is told about the end of the lease: it moved after a request whose answer was
 * lost, it moved while the dialog was open, or it is already as late as the request asked for.
 */
export type News = 'moved' | 'changed' | 'lasts' | null;

function askedFor({ hours, until }: Extension, target: string): string {
  if (until !== null) return `Asked for a lease until ${dateTime(target)}`;
  return `Asked for ${amountInWords(hours ?? 0, 'hours').replace(' ', ' more ')}`;
}

/**
 * What is typed in the Extend dialog, and its request. Time is added once: a request whose answer
 * was lost is repeated as it was, and nothing is sent after the end of the lease has moved until
 * the reader has seen the new one.
 */
export function useExtension({
  allocation,
  operations,
  lost,
  onLost,
  onAsked,
  onClose,
}: {
  allocation: ComputeAllocation;
  operations: ComputeOperation[];
  /** The last request, while it is not known whether it arrived. */
  lost: LostRequest | null;
  onLost: (request: LostRequest | null) => void;
  onAsked: (operation: ComputeOperation) => void;
  onClose: () => void;
}) {
  const { policy } = allocation;
  // The end that an answer told of, which the page may not have read yet.
  const [granted, setGranted] = useState<string | null>(null);
  const lease =
    time(granted) > time(allocation.expires_at)
      ? { ...allocation, expires_at: granted }
      : allocation;
  const end = lease.expires_at;
  const recent = recentRequest(allocation, operations, lost, Date.now());
  // The lost request, where the page has read since that it arrived.
  const arrived = lost && operations.find(({ request_id }) => request_id === lost.id);
  const moved = lost !== null && hasMovedOn(lost, lease);
  const unexplained = moved && !arrived;
  const [news, setNews] = useState<News>(unexplained ? 'moved' : null);
  const [typed, setTyped] = useState<Extension>(() => {
    if (moved || addsTo(recent)) return newExtension(policy.reason, null);
    return lost?.typed ?? newExtension(policy.reason);
  });
  const [answer, setAnswer] = useState<ComputeOperation | null>(null);
  const [counted, setCounted] = useState(time(end));
  // The end has changed, and nothing says yet that the reader has seen the new one.
  const [unseen, setUnseen] = useState(false);
  const [held, setHeld] = useState(false);
  const { busy, error, run, clear } = useAction();
  const sending = busy !== false;
  if (counted !== time(end) && !sending) {
    setCounted(time(end));
    setUnseen(true);
    setNews(unexplained ? 'moved' : 'changed');
    // What was typed may have been granted, also after an answer that said otherwise, and would be
    // added once more.
    if (moved || answer) setTyped(newExtension(typed.reason, null));
  }

  const { target, refusal } = targetOf(typed, lease);
  const ready = target !== null && typed.reason.trim() !== '';
  const repeats =
    lost?.target === target &&
    lost?.typed.reason === typed.reason &&
    !(arrived && hasStopped(arrived));

  const edit = (change: Partial<Extension>) => {
    setTyped({ ...typed, ...change, now: Date.now() });
    // The new end stands under the amount, and an edit of the reason does not look at it.
    if ('hours' in change || 'until' in change) setUnseen(false);
    setHeld(false);
    setAnswer(null);
    clear();
  };

  const ask = async (target: string) => {
    const id = repeats && lost ? lost.id : crypto.randomUUID();
    let operation: ComputeOperation;
    try {
      operation = await operationOf(id, (requestId) =>
        extendComputeAllocation(allocation.id, {
          request_id: requestId,
          target_expires_at: target,
          reason: typed.reason.trim(),
        }),
      );
    } catch (cause) {
      onLost(mayHaveArrived(cause) ? { id, typed, target, before: end } : null);
      throw cause;
    }
    onLost(null);
    onAsked(operation);
    if (isInProgress(operation.state)) {
      toast.success(askedFor(typed, target));
      onClose();
      return;
    }
    // An earlier request, sent once more, is answered with what came of it.
    if (addsTo(operation)) setTyped(newExtension(typed.reason, null));
    if (operation.state !== 'succeeded') {
      setAnswer(operation);
      return;
    }
    const lasts = grantedEnd(operation, target);
    setGranted(lasts);
    setCounted(Math.max(time(end), time(lasts)));
    setNews('lasts');
  };

  return {
    /** The lease with the latest end that is known. */
    lease,
    recent,
    arrived: Boolean(arrived),
    typed,
    edit,
    target,
    refusal,
    ready,
    /** Asking now sends the lost request once more. */
    repeats,
    news,
    /** The request that the last press sent, where it came to nothing. */
    answer,
    /** The last press sent nothing, because the end had changed. */
    held,
    sending,
    error,
    submit: () => {
      if (!ready) return;
      setUnseen(false);
      setHeld(unseen);
      if (unseen) return;
      setNews(null);
      setAnswer(null);
      void run(() => ask(target));
    },
    close: () => {
      if (moved) onLost(null);
      onClose();
    },
  };
}
