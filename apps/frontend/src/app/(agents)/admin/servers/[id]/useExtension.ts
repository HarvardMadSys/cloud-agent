import { useState } from 'react';
import toast from 'react-hot-toast';

import { amountInWords } from '@/lib/amounts';
import {
  extendComputeAllocation,
  type ComputeAllocation,
  type ComputeOperation,
} from '@/lib/api/compute';
import { useAction } from '@/lib/useAction';

import { operationOf } from '../../hosts/useComputeIntent';
import { dateTime } from '../../shared';
import {
  addsTo,
  hasMovedOn,
  mayHaveArrived,
  newExtension,
  targetOf,
  type Extension,
  type LostRequest,
} from './extension';

/** What the reader is told about the end of the lease, which moved without this dialog. */
export type News = 'extended' | 'changed' | null;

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
  recent,
  lost,
  onLost,
  onAsked,
  onClose,
}: {
  allocation: ComputeAllocation;
  recent: ComputeOperation | null;
  /** The last request, while it is not known whether it arrived. */
  lost: LostRequest | null;
  onLost: (request: LostRequest | null) => void;
  onAsked: (operation: ComputeOperation) => void;
  onClose: () => void;
}) {
  const { expires_at: end, policy } = allocation;
  const extended = lost !== null && hasMovedOn(lost, allocation);
  const [news, setNews] = useState<News>(extended ? 'extended' : null);
  const [typed, setTyped] = useState<Extension>(() => {
    if (extended || addsTo(recent)) return newExtension(policy.reason, null);
    return lost?.typed ?? newExtension(policy.reason);
  });
  const [counted, setCounted] = useState(end);
  // The end has changed, and nothing says yet that the reader has seen the new one.
  const [unseen, setUnseen] = useState(false);
  const [held, setHeld] = useState(false);
  const { busy, error, run, clear } = useAction();
  const sending = busy !== false;
  if (counted !== end && !sending) {
    setCounted(end);
    setUnseen(true);
    setNews(extended ? 'extended' : 'changed');
    // What was typed has been granted, and would be added once more.
    if (extended) setTyped(newExtension(typed.reason, null));
  }

  const { target, refusal } = targetOf(typed, allocation);
  const ready = target !== null && typed.reason.trim() !== '';
  const repeats = lost?.target === target && lost?.typed.reason === typed.reason;

  const edit = (change: Partial<Extension>) => {
    setTyped({ ...typed, ...change, now: Date.now() });
    setUnseen(false);
    setHeld(false);
    clear();
  };

  const ask = async (target: string) => {
    const id = repeats && lost ? lost.id : crypto.randomUUID();
    try {
      const operation = await operationOf(id, (requestId) =>
        extendComputeAllocation(allocation.id, {
          request_id: requestId,
          target_expires_at: target,
          reason: typed.reason.trim(),
        }),
      );
      onLost(null);
      onAsked(operation);
    } catch (cause) {
      onLost(mayHaveArrived(cause) ? { id, typed, target, before: end } : null);
      throw cause;
    }
    toast.success(askedFor(typed, target));
    onClose();
  };

  return {
    typed,
    edit,
    target,
    refusal,
    ready,
    /** Asking now sends the lost request once more. */
    repeats,
    news,
    /** The last press sent nothing, because the end had changed. */
    held,
    sending,
    error,
    submit: () => {
      if (!ready) return;
      setUnseen(false);
      setHeld(unseen);
      if (!unseen) void run(() => ask(target));
    },
    close: () => {
      if (news === 'extended') onLost(null);
      onClose();
    },
  };
}
