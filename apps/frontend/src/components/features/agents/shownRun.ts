'use client';

// The open task page's turn, for the sidebar row of the same conversation, so that both show a
// run's end at the same moment.

import { useEffect, useSyncExternalStore } from 'react';

import { isActiveJobState } from './conversationJob';
import type { AgentJob } from './types';

/** What a sidebar row's icon reads from a turn. */
export type ShownRun = Pick<
  AgentJob,
  'id' | 'threadId' | 'turnNo' | 'state' | 'conversationState' | 'failureCause' | 'signInWait'
>;

const shown = new Map<string, ShownRun>();
const listeners = new Set<() => void>();

function changed(): void {
  for (const listener of [...listeners]) listener();
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Show `run` as its conversation's state until the returned function withdraws it. */
export function showRun(run: ShownRun): () => void {
  shown.set(run.threadId, run);
  changed();
  return () => {
    if (shown.get(run.threadId) !== run) return;
    shown.delete(run.threadId);
    changed();
  };
}

export function useShowRun({
  id,
  threadId,
  turnNo,
  state,
  conversationState,
  failureCause,
  signInWait,
}: ShownRun): void {
  useEffect(
    () => showRun({ id, threadId, turnNo, state, conversationState, failureCause, signInWait }),
    [id, threadId, turnNo, state, conversationState, failureCause, signInWait],
  );
}

/**
 * The turn a sidebar row's icon reads: the open page's, when it is at the row's turn or a later
 * one, or the row's own. Of the same turn, the copy that has it ended wins, so a page whose stream
 * stalled cannot keep the row's spinner.
 */
export function useRowRun<T extends ShownRun>(job: T): ShownRun {
  const run = useSyncExternalStore(
    subscribe,
    () => shown.get(job.threadId),
    () => undefined,
  );
  if (!run) return job;
  if (run.turnNo > job.turnNo) return run;
  if (run.id !== job.id) return job;
  return isActiveJobState(run.state) && !isActiveJobState(job.state) ? job : run;
}
