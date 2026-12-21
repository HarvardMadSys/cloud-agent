'use client';

// The open task page's turn, as the page reads it, for the sidebar row of the
// same conversation. The page follows its turn's own event stream and reads
// the turn's row when the stream ends, while the sidebar reads its list when
// a change is pushed or its clock runs, so the two used to show a run's end at
// different moments. The row of the conversation the page shows takes the
// page's state instead (`ConversationStatusIcon`), unless its list has read a
// later turn than the page shows.

import { useEffect, useSyncExternalStore } from 'react';

import { isActiveJobState } from './conversationJob';
import type { AgentJob } from './types';

/** What a sidebar row's icon reads from a turn. */
export type ShownRun = Pick<
  AgentJob,
  'id' | 'threadId' | 'turnNo' | 'state' | 'conversationState' | 'failureCause'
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

/** Publish the page's turn while the page shows it. */
export function useShowRun({
  id,
  threadId,
  turnNo,
  state,
  conversationState,
  failureCause,
}: ShownRun): void {
  useEffect(
    () => showRun({ id, threadId, turnNo, state, conversationState, failureCause }),
    [id, threadId, turnNo, state, conversationState, failureCause],
  );
}

/**
 * The turn a sidebar row's icon reads: the open page's, when the page shows
 * this conversation at the row's turn or a later one, or the row's own. Of the
 * same turn, the copy that has it ended wins, so a page whose stream stalled
 * cannot keep the row's spinner once the list has read the turn's end.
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
